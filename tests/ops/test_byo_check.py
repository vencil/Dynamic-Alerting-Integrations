"""Tests for byo_check.py — BYO Prometheus & Alertmanager integration verification."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest


import _lib_tenant_read  # noqa: E402
import byo_check as bc  # noqa: E402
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


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _args(**kwargs):
    defaults = {
        "prometheus": "http://localhost:9090",
        "alertmanager": "http://localhost:9093",
        "json": False,
        "target": "all",
    }
    defaults.update(kwargs)
    return SimpleNamespace(**defaults)


def _patch_http(get):
    """Patch the HTTP fetch byo_check reads through: the lib's, which every
    reader uses (#3133)."""
    import contextlib
    import _lib_prometheus
    stack = contextlib.ExitStack()
    stack.enter_context(patch.object(_lib_prometheus, "http_get_json", side_effect=get))
    return stack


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
    This converts to query_prometheus's (results, error) format.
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


# ---------------------------------------------------------------------------
# query_prometheus
# ---------------------------------------------------------------------------
class TestQueryPrometheus:
    """Tests via monkeypatch — query_prometheus is an alias to _lib_prometheus.instant_or_error."""

    def test_success(self, monkeypatch):
        fake = lambda prom_url, promql: ([{"metric": {}, "value": [1, "42"]}], None)
        monkeypatch.setattr(bc, "query_prometheus", fake)
        results, err = bc.query_prometheus("http://prom:9090", "up")
        assert err is None
        assert len(results) == 1
        assert results[0]["value"][1] == "42"

    def test_error(self, monkeypatch):
        fake = lambda prom_url, promql: (None, "connection refused")
        monkeypatch.setattr(bc, "query_prometheus", fake)
        results, err = bc.query_prometheus("http://prom:9090", "up")
        assert results is None
        assert "connection refused" in err

    def test_non_success_status(self, monkeypatch):
        fake = lambda prom_url, promql: (None, "bad query")
        monkeypatch.setattr(bc, "query_prometheus", fake)
        results, err = bc.query_prometheus("http://prom:9090", "bad{")
        assert results is None
        assert "bad query" in err


# ---------------------------------------------------------------------------
# check_prometheus
# ---------------------------------------------------------------------------
class TestCheckPrometheus:
    def test_unreachable_returns_single_fail(self):
        """If Prometheus is unreachable, return early with 1 fail check."""
        with patch("urllib.request.urlopen", side_effect=OSError("refused")):
            checks = bc.check_prometheus(_args())
        assert len(checks) == 1
        assert checks[0]["status"] == "fail"
        assert checks[0]["check"] == "prometheus_reachable"

    def test_all_pass(self):
        """Happy path: all checks pass."""
        mock_resp = MagicMock()
        mock_resp.read.return_value = b"OK"
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)

        prom_mapping = {
            "tenant": (
                {"status": "success", "data": {"result": [
                    {"metric": {"tenant": "db-a"}, "value": [1, "1"]},
                ]}}, None),
            "threshold": (
                {"status": "success", "data": {"result": [
                    {"metric": {}, "value": [1, "1"]},
                ]}}, None),
            "user_threshold": (
                {"status": "success", "data": {"result": [
                    {"value": [1, "10"]},
                ]}}, None),
            "tenant:": (
                {"status": "success", "data": {"result": [
                    {"value": [1, "5"]},
                ]}}, None),
            "alert_threshold": (
                {"status": "success", "data": {"result": [
                    {"value": [1, "3"]},
                ]}}, None),
        }
        http_mapping = {
            "rules": (
                {"status": "success", "data": {"groups": [
                    {"name": "mariadb-alerts", "rules": [
                        {"name": "test", "lastError": ""},
                    ]},
                ]}}, None),
        }

        with patch("urllib.request.urlopen", return_value=mock_resp):
            with _patch_http(_mock_http_get_json(http_mapping)):
                with patch.object(bc, "query_prometheus", side_effect=_mock_query_prometheus(prom_mapping)):
                    checks = bc.check_prometheus(_args())

        statuses = {c["check"]: c["status"] for c in checks}
        assert statuses["prometheus_reachable"] == "pass"
        assert statuses["step1_tenant_label"] == "pass"

    def test_no_tenant_label_warns(self):
        """When no tenant label found, returns warn."""
        mock_resp = MagicMock()
        mock_resp.read.return_value = b"OK"
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)

        prom_mapping = {
            "tenant": (
                {"status": "success", "data": {"result": []}}, None),
            "threshold": (
                {"status": "success", "data": {"result": []}}, None),
            "user_threshold": (
                {"status": "success", "data": {"result": []}}, None),
        }
        http_mapping = {
            "rules": (
                {"status": "success", "data": {"groups": []}}, None),
        }

        with patch("urllib.request.urlopen", return_value=mock_resp):
            with _patch_http(_mock_http_get_json(http_mapping)):
                with patch.object(bc, "query_prometheus", side_effect=_mock_query_prometheus(prom_mapping)):
                    checks = bc.check_prometheus(_args())

        tenant_check = next(c for c in checks if c["check"] == "step1_tenant_label")
        assert tenant_check["status"] == "warn"


# ---------------------------------------------------------------------------
# check_alertmanager
# ---------------------------------------------------------------------------
class TestCheckAlertmanager:
    def test_unreachable_returns_single_fail(self):
        with patch("urllib.request.urlopen", side_effect=OSError("refused")):
            checks = bc.check_alertmanager(_args())
        assert len(checks) == 1
        assert checks[0]["status"] == "fail"
        assert checks[0]["check"] == "alertmanager_ready"

    def test_all_pass(self):
        mock_resp = MagicMock()
        mock_resp.read.return_value = b"OK"
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)

        # A realistic dedup rule (the generator's shape since #3899): tenant and
        # metric_group are presence-gated on both sides, so the semantic check
        # has nothing to flag.
        config_yaml = (
            "route:\n"
            "  receiver: 'null'\n"
            "  routes:\n"
            "    - receiver: 'null'\n"
            "      match:\n"
            "        tenant: db-a\n"
            "receivers:\n"
            "  - name: 'null'\n"
            "inhibit_rules:\n"
            "  - source_matchers: ['severity=\"critical\"', 'metric_group=~\".+\"', 'tenant=~\".+\"']\n"
            "    target_matchers: ['severity=\"warning\"', 'metric_group=~\".+\"', 'tenant=~\".+\"']\n"
            "    equal: ['tenant', 'metric_group']\n"
        )
        mapping = {
            "status": ({"config": {"original": config_yaml}}, None),
            "alerts": (
                [{"labels": {"alertname": "Test", "tenant": "db-a"}}], None,
            ),
            "silences": (
                [{"status": {"state": "active"}, "id": "1"}], None,
            ),
        }

        with patch("urllib.request.urlopen", return_value=mock_resp):
            with _patch_http(_mock_http_get_json(mapping)):
                checks = bc.check_alertmanager(_args())

        statuses = {c["check"]: c["status"] for c in checks}
        assert statuses["alertmanager_ready"] == "pass"
        assert statuses["alertmanager_tenant_routes"] == "pass"
        assert statuses["alertmanager_inhibit_rules"] == "pass"
        assert statuses["alertmanager_inhibit_semantics"] == "pass"
        assert statuses["alertmanager_alerts"] == "pass"
        assert statuses["alertmanager_silences"] == "pass"

    def test_no_tenant_routes_warns(self):
        mock_resp = MagicMock()
        mock_resp.read.return_value = b"OK"
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)

        mapping = {
            "status": ({"config": {"original": "route:\n  receiver: default"}}, None),
            "alerts": ([], None),
            "silences": ([], None),
        }

        with patch("urllib.request.urlopen", return_value=mock_resp):
            with _patch_http(_mock_http_get_json(mapping)):
                checks = bc.check_alertmanager(_args())

        routes_check = next(c for c in checks if c["check"] == "alertmanager_tenant_routes")
        assert routes_check["status"] == "warn"


# ---------------------------------------------------------------------------
# format_output
# ---------------------------------------------------------------------------
class TestFormatOutput:
    def test_json_mode(self):
        checks = [{"check": "test", "status": "pass", "detail": "ok"}]
        result = bc.format_output("prometheus", checks, json_output=True)
        assert result["section"] == "prometheus"
        assert len(result["checks"]) == 1

    def test_text_mode(self, capsys):
        checks = [
            {"check": "test_pass", "status": "pass", "detail": "ok"},
            {"check": "test_fail", "status": "fail", "detail": "bad"},
        ]
        result = bc.format_output("test", checks, json_output=False)
        assert result is None
        captured = capsys.readouterr()
        assert "TEST" in captured.out
        assert "1/2 passed" in captured.out


# ---------------------------------------------------------------------------
# main (CLI)
# ---------------------------------------------------------------------------
class TestMain:
    def test_json_output(self, capsys):
        mock_resp = MagicMock()
        mock_resp.read.return_value = b"OK"
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)

        with patch("urllib.request.urlopen", side_effect=OSError("refused")):
            with patch("sys.argv", ["byo_check.py", "prometheus", "--json"]):
                rc = _exit_code(bc.main)
        # #452/#737: unreachable Prometheus = transport caller-error → exit 2.
        # #3617: no check answered, so no document — stdout empty, stderr
        # names the unanswered check.
        assert rc == 2
        out = capsys.readouterr()
        assert out.out == ""
        assert "ERROR: nothing was answered: prometheus prometheus_reachable" in out.err, out.err

    def test_all_target(self):
        with patch("urllib.request.urlopen", side_effect=OSError("refused")):
            with patch("sys.argv", ["byo_check.py", "all", "--json"]):
                rc = _exit_code(bc.main)
        # #452/#737: unreachable endpoints = transport caller-error → exit 2
        assert rc == 2


# ---------------------------------------------------------------------------
# Step 4: disk-recipe prerequisite (#692 P0③ W3) — kubelet volume-stats scraped
# AND tenant-attributed when a tenant declared a disk-fill custom alert.
# ---------------------------------------------------------------------------
def _disk_query(declaring, arriving, running, arriving_err=None, running_err=None):
    """Mock query_prometheus for Step 4 scenarios; declaring/arriving/running are
    lists of tenant names. Earlier steps' queries return [] (benign — those checks
    are warn/fail but the tests only assert the step4 result). Order matters: the
    declaring query is matched on its `metric=~` regex BEFORE the available_bytes
    substring it also contains. arriving_err simulates the volume-stats query itself
    erroring (transient) — distinct from a real empty result."""
    def _r(tenants):
        return [{"metric": {"tenant": t}, "value": [1, "1"]} for t in tenants]

    def _query(prom_url, promql):
        # declaring: the only query carrying BOTH user_threshold and volume-stats.
        if "user_threshold" in promql and "kubelet_volume_stats" in promql:
            return _r(declaring), None
        if "kubelet_volume_stats_available_bytes" in promql:
            return (None, arriving_err) if arriving_err else (_r(arriving), None)
        if "label_replace" in promql and "kube_pod_status_phase" in promql:
            return (None, running_err) if running_err else (_r(running), None)
        return [], None  # steps 1-3 benign
    return _query


class TestStep4DiskRecipePrereq:
    def _run(self, query_fn):
        mock_resp = MagicMock()
        mock_resp.read.return_value = b"OK"
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)
        with patch("urllib.request.urlopen", return_value=mock_resp):
            with _patch_http(_mock_http_get_json({"rules": ({"status": "success", "data": {"groups": []}}, None)})):
                with patch.object(bc, "query_prometheus", side_effect=query_fn):
                    return bc.check_prometheus(_args())

    def _step4(self, checks):
        return next(c for c in checks if c["check"] == "step4_disk_recipe_prereq")

    def test_skip_when_no_disk_recipes(self):
        """No disk-fill recipe declared → step is N/A (skip), not a false alarm."""
        checks = self._run(_disk_query(declaring=[], arriving=[], running=[]))
        assert self._step4(checks)["status"] == "skip"

    def test_fail_platform_wide_no_volume_stats(self):
        """Disk recipes declared but ZERO tenant-attributed volume-stats arrive —
        the rollout-storm misconfiguration this step exists to catch."""
        checks = self._run(_disk_query(declaring=["db-a", "db-b"], arriving=[], running=["db-a", "db-b"]))
        c = self._step4(checks)
        assert c["status"] == "fail"
        assert "NO" in c["detail"]

    def test_warn_partial_missing_tenant(self):
        """Some tenants attributed, but a declaring+running tenant has none."""
        checks = self._run(_disk_query(declaring=["db-a", "db-b"], arriving=["db-a"], running=["db-a", "db-b"]))
        c = self._step4(checks)
        assert c["status"] == "warn"
        assert "db-b" in c["detail"]

    def test_pass_all_attributed(self):
        checks = self._run(_disk_query(declaring=["db-a"], arriving=["db-a"], running=["db-a"]))
        assert self._step4(checks)["status"] == "pass"

    def test_running_guard_excludes_unstarted_tenant(self):
        """db-b declared but NOT running yet → not flagged (running-pods guard),
        so a tenant mid-rollout with no workload up does not false-alarm."""
        checks = self._run(_disk_query(declaring=["db-a", "db-b"], arriving=["db-a"], running=["db-a"]))
        assert self._step4(checks)["status"] == "pass"

    @pytest.mark.parametrize("leg", ["arriving_err", "running_err"])
    def test_a_follow_up_not_answered_is_a_caller_error(self, leg):
        """#3133: an error on the volume-stats or the running query is not read
        as an absence (no false platform-wide fail) and is no longer a warn —
        the step was not measured: a caller error (exit 2)."""
        checks = self._run(_disk_query(declaring=["db-a"], arriving=[], running=["db-a"],
                                       **{leg: "query timeout"}))
        c = self._step4(checks)
        assert (c["status"], c.get("caller_error")) == ("fail", True)
        assert c["detail"] == "Query failed: query timeout"

    def test_warn_not_fail_when_no_declaring_tenant_running_yet(self):
        """Onboarding window: disk recipe declared but the workload isn't deployed
        yet (no running pods) → advisory warn, NOT a false platform-wide fail (the
        running-pods guard must gate the fail, not just the partial-warn). Regression
        for the adversarial-review finding."""
        checks = self._run(_disk_query(declaring=["db-a", "db-b"], arriving=[], running=[]))
        c = self._step4(checks)
        assert c["status"] == "warn"
        assert "running pods yet" in c["detail"]

    def test_scope_mirrors_sentinel_exactly(self):
        """Step 4 MUST query the same scope as the CustomRecipeDiskInert sentinel —
        metric set (available_bytes OR used_bytes, exact, NO broad regex) AND the
        declared tenants' namespaces on the running leg — else onboarding/runtime
        split-brain (a namespace the sentinel ignores would false-fail byo_check).
        Gemini adversarial finding; capture the issued PromQL and assert parity with
        rule-pack-kubernetes (#4990: the scope is the tenants' namespaces, spelled out
        because a BYO Prometheus may not load the kubernetes pack's recording)."""
        seen = []
        def _rec(prom_url, promql):
            seen.append(promql)
            if "user_threshold" in promql and "kubelet_volume_stats" in promql:
                return [{"metric": {"tenant": "db-a"}, "value": [1, "1"]}], None
            return [], None
        mock_resp = MagicMock()
        mock_resp.read.return_value = b"OK"
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)
        with patch("urllib.request.urlopen", return_value=mock_resp):
            with _patch_http(_mock_http_get_json({"rules": ({"status": "success", "data": {"groups": []}}, None)})):
                with patch.object(bc, "query_prometheus", side_effect=_rec):
                    bc.check_prometheus(_args())
        declaring = next(q for q in seen if "user_threshold" in q and "kubelet_volume_stats" in q)
        running = next(q for q in seen if "kube_pod_status_phase" in q)
        # metric-set parity: exact-OR of available + used, NOT a broad regex.
        assert 'metric="kubelet_volume_stats_available_bytes"' in declaring
        assert 'metric="kubelet_volume_stats_used_bytes"' in declaring
        assert "=~" not in declaring
        # namespace-scope parity with the sentinel's pods-leg: the declared set,
        # no namespace pattern.
        assert (f"* on(namespace) group_left(tenant) ({bc._lib_metric_sources.TENANT_NAMESPACE_SET})"
                in running)
        assert "namespace=~" not in running


# ---------------------------------------------------------------------------
# Step 5: disk-IOPS-recipe prerequisite (#692 P0④) — container_fs scraped AND
# tenant-attributed; the codified FIDELITY GATE (blkio-bypass → fail-loud).
# ---------------------------------------------------------------------------
def _iops_query(declaring, arriving, running, arriving_err=None, running_err=None):
    """Mock query_prometheus for Step 5 scenarios. Earlier steps (incl Step 4's
    kubelet_volume_stats queries) return [] → Step 4 skips. The container_fs declaring
    query is matched before the container_fs_writes_total arriving substring."""
    def _r(tenants):
        return [{"metric": {"tenant": t}, "value": [1, "1"]} for t in tenants]

    def _query(prom_url, promql):
        if "user_threshold" in promql and "container_fs" in promql:
            return _r(declaring), None
        if "container_fs_writes_total" in promql:
            return (None, arriving_err) if arriving_err else (_r(arriving), None)
        if "label_replace" in promql and "kube_pod_status_phase" in promql:
            return (None, running_err) if running_err else (_r(running), None)
        return [], None  # steps 1-4 benign (no kubelet_volume_stats declared)
    return _query


class TestStep5DiskIopsRecipePrereq:
    def _run(self, query_fn):
        mock_resp = MagicMock()
        mock_resp.read.return_value = b"OK"
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)
        with patch("urllib.request.urlopen", return_value=mock_resp):
            with _patch_http(_mock_http_get_json({"rules": ({"status": "success", "data": {"groups": []}}, None)})):
                with patch.object(bc, "query_prometheus", side_effect=query_fn):
                    return bc.check_prometheus(_args())

    def _step5(self, checks):
        return next(c for c in checks if c["check"] == "step5_disk_iops_recipe_prereq")

    def test_skip_when_no_iops_recipes(self):
        checks = self._run(_iops_query(declaring=[], arriving=[], running=[]))
        assert self._step5(checks)["status"] == "skip"

    def test_fail_blkio_bypass_no_container_fs(self):
        """The fidelity gate: IOPS recipes declared + pods running, but container_fs is
        0 (not scraped, or storage bypasses cgroup blkio — NFS/EFS) → fail-loud."""
        checks = self._run(_iops_query(declaring=["db-a", "db-b"], arriving=[], running=["db-a", "db-b"]))
        c = self._step5(checks)
        assert c["status"] == "fail"
        assert "blkio" in c["detail"]

    def test_warn_partial_missing_tenant(self):
        checks = self._run(_iops_query(declaring=["db-a", "db-b"], arriving=["db-a"], running=["db-a", "db-b"]))
        c = self._step5(checks)
        assert c["status"] == "warn"
        assert "db-b" in c["detail"]

    def test_pass_all_attributed(self):
        checks = self._run(_iops_query(declaring=["db-a"], arriving=["db-a"], running=["db-a"]))
        assert self._step5(checks)["status"] == "pass"

    def test_warn_not_fail_when_no_declaring_tenant_running_yet(self):
        checks = self._run(_iops_query(declaring=["db-a", "db-b"], arriving=[], running=[]))
        c = self._step5(checks)
        assert c["status"] == "warn"
        assert "running pods yet" in c["detail"]

    @pytest.mark.parametrize("leg", ["arriving_err", "running_err"])
    def test_a_follow_up_not_answered_is_a_caller_error(self, leg):
        """#3133: as Step 4."""
        checks = self._run(_iops_query(declaring=["db-a"], arriving=[], running=["db-a"],
                                       **{leg: "query timeout"}))
        c = self._step5(checks)
        assert (c["status"], c.get("caller_error")) == ("fail", True)
        assert c["detail"] == "Query failed: query timeout"


# ---------------------------------------------------------------------------
# --prometheus env-var fallback (add_prometheus_arg / README §6.1)
# ---------------------------------------------------------------------------
class TestPrometheusEnvFallback:
    """`--prometheus` falls back to $PROMETHEUS_URL (#3528: resolved where the
    tool queries, through `_lib_io.prometheus_url` — no longer the argparse
    default).

    byo-check was previously hardcoded to http://localhost:9090, so a
    standalone run ignored $PROMETHEUS_URL entirely. The tool now resolves it
    itself (env → else localhost); the dispatcher injects nothing (#3528).
    """

    def _run_main_capture_url(self, monkeypatch, argv):
        # #3528: the env is resolved where the tool queries
        # (`_lib_io.prometheus_url` inside check_prometheus), not as the
        # argparse default — so the URL is read off the first request.
        captured = {}
        suffix = "/-/healthy"

        def fake_probe_health(url, *a, **k):
            assert url.endswith(suffix), url
            captured["url"] = url[:-len(suffix)]
            return None, "down"  # stop at step 0

        monkeypatch.setattr(bc, "probe_health", fake_probe_health)
        monkeypatch.setattr(sys, "argv", argv)
        _exit_code(bc.main)
        return captured["url"]

    def test_uses_env_when_flag_absent(self, monkeypatch):
        """--prometheus omitted + $PROMETHEUS_URL set → uses the env value."""
        monkeypatch.setenv("PROMETHEUS_URL", "http://test:1234")
        url = self._run_main_capture_url(
            monkeypatch, ["byo_check.py", "prometheus"])
        assert url == "http://test:1234"

    def test_falls_back_to_localhost_when_env_unset(self, monkeypatch):
        """--prometheus omitted + env unset → byte-identical old default."""
        monkeypatch.delenv("PROMETHEUS_URL", raising=False)
        url = self._run_main_capture_url(
            monkeypatch, ["byo_check.py", "prometheus"])
        assert url == "http://localhost:9090"

    def test_explicit_flag_overrides_env(self, monkeypatch):
        """Explicit --prometheus always wins over $PROMETHEUS_URL."""
        monkeypatch.setenv("PROMETHEUS_URL", "http://test:1234")
        url = self._run_main_capture_url(
            monkeypatch,
            ["byo_check.py", "prometheus", "--prometheus", "http://cli:9099"])
        assert url == "http://cli:9099"


# ---------------------------------------------------------------------------
# Pure judge helpers (da-tools ROI refactor W5). Each takes an already-fetched
# query result (+ error) and returns the check dict — no IO. These lock the
# per-step pass/warn/fail/skip boundaries, the caller_error tagging (transport
# failure → exit 2 downstream), and the detail-string formatting.
# ---------------------------------------------------------------------------
def _tenants(*names):
    return [{"metric": {"tenant": t}, "value": [1, "1"]} for t in names]


def _value(n):
    return [{"value": [1, str(n)]}]


class TestJudgeReachable:
    def test_pass_on_no_error(self):
        assert bc._judge_reachable(None) == {
            "check": "prometheus_reachable",
            "status": "pass",
            "detail": "Prometheus is healthy",
        }

    def test_fail_carries_caller_error(self):
        c = bc._judge_reachable(OSError("connection refused"))
        assert c["check"] == "prometheus_reachable"
        assert c["status"] == "fail"
        assert c["caller_error"] is True  # transport failure → exit 2
        assert c["detail"] == "Cannot reach Prometheus: connection refused"

    def test_detail_truncated_to_60(self):
        c = bc._judge_reachable(OSError("E" * 200))
        # "Cannot reach Prometheus: " + first 60 chars of str(err)
        assert c["detail"] == "Cannot reach Prometheus: " + "E" * 60


class TestJudgeStep1TenantLabel:
    def test_err_is_caller_error_fail(self):
        c = bc._judge_step1_tenant_label(None, "boom" * 40)
        assert c["status"] == "fail"
        assert c["caller_error"] is True
        assert c["detail"] == "Query failed: " + ("boom" * 40)[:60]

    def test_results_pass_sorted_and_capped(self):
        c = bc._judge_step1_tenant_label(_tenants("db-c", "db-a", "db-b"), None)
        assert c["status"] == "pass"
        assert "caller_error" not in c
        assert c["detail"] == "tenant label found on 3 tenant(s): db-a, db-b, db-c"

    def test_results_join_capped_at_10(self):
        many = ["db-%02d" % i for i in range(15)]
        c = bc._judge_step1_tenant_label(_tenants(*many), None)
        assert c["status"] == "pass"
        assert c["detail"].startswith("tenant label found on 15 tenant(s): ")
        # only the first 10 (sorted) tenant ids appear in the joined tail
        assert c["detail"].count("db-") == 10

    @pytest.mark.parametrize("labelled", [(), ("db-a",)], ids=["none", "some"])
    def test_a_target_without_the_label_warns(self, labelled):
        rows = [{"metric": {}, "value": [1, "1"]}] + _tenants(*labelled)
        c = bc._judge_step1_tenant_label(rows, None)
        assert c["status"] == "warn"
        assert "have no tenant label" in c["detail"]
        assert ("db-a" in c["detail"]) == bool(labelled)

    def test_empty_results_warn(self):
        c = bc._judge_step1_tenant_label([], None)
        assert c["status"] == "warn"
        assert "caller_error" not in c
        assert "whose `namespace` is a tenant's" in c["detail"]


class TestJudgeStep2ThresholdExporterScrape:
    def test_err_caller_error(self):
        c = bc._judge_step2_threshold_exporter_scrape(None, "boom")
        assert c["status"] == "fail"
        assert c["caller_error"] is True

    def test_all_up_pass(self):
        c = bc._judge_step2_threshold_exporter_scrape(_value("1") + _value("1"), None)
        assert c["status"] == "pass"
        assert c["detail"] == "2 target(s), all UP"

    def test_some_down_warn(self):
        c = bc._judge_step2_threshold_exporter_scrape(_value("1") + _value("0"), None)
        assert c["status"] == "warn"
        assert c["detail"] == "2 target(s), some targets DOWN"

    def test_one_target_warns(self):
        # #4582: a scrape of the Service address is one target for every replica
        c = bc._judge_step2_threshold_exporter_scrape(_value("1"), None)
        assert c["status"] == "warn"
        assert "ThresholdExporterTooFewReplicas" in c["detail"]

    def test_empty_fail_no_caller_error(self):
        c = bc._judge_step2_threshold_exporter_scrape([], None)
        assert c["status"] == "fail"
        assert "caller_error" not in c  # a missing scrape job is a real violation, not transport
        assert c["detail"].startswith('No up{job="threshold-exporter"} series')

    def test_step2_queries_what_the_platform_alerts_select(self):
        """#4582: step 2 used a loose `job=~".*threshold.*|.*dynamic.*"`, so a scrape
        job named otherwise passed while ThresholdExporterAbsent fired. It now
        issues the selector the platform pack's threshold-exporter alerts read."""
        seen = []

        def _rec(prom_url, promql):
            seen.append(promql)
            return [], None
        mock_resp = MagicMock()
        mock_resp.read.return_value = b"OK"
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)
        with patch("urllib.request.urlopen", return_value=mock_resp):
            with _patch_http(_mock_http_get_json({"rules": ({"status": "success", "data": {"groups": []}}, None)})):
                with patch.object(bc, "query_prometheus", side_effect=_rec):
                    bc.check_prometheus(_args())
        step2 = [q for q in seen if q.startswith("up{")]
        assert step2 == [bc.THRESHOLD_EXPORTER_UP_QUERY], seen
        import _lib_consumer_read as cr
        exprs = {r["alert"]: r["expr"]
                 for pack in cr.RULE_PACKS.files_under(Path(__file__).resolve().parents[2])
                 for doc in cr.any_yaml_documents(str(pack)) if isinstance(doc, dict)
                 for g in doc.get("groups", [])
                 for r in g.get("rules", []) if "alert" in r}
        for alert in ("ThresholdExporterDown", "ThresholdExporterAbsent", "ThresholdExporterTooFewReplicas"):
            assert bc.THRESHOLD_EXPORTER_UP_QUERY in exprs[alert], alert
        assert exprs["ThresholdExporterTooFewReplicas"].strip().endswith(
            f"< {bc.THRESHOLD_EXPORTER_MIN_REPLICAS}"), exprs["ThresholdExporterTooFewReplicas"]


class TestJudgeStep2UserThresholdMetrics:
    def test_err_caller_error(self):
        c = bc._judge_step2_user_threshold_metrics(None, "boom")
        assert c["status"] == "fail"
        assert c["caller_error"] is True

    def test_positive_count_pass(self):
        c = bc._judge_step2_user_threshold_metrics(_value("7"), None)
        assert c["status"] == "pass"
        assert c["detail"] == "7 user_threshold series found"

    def test_zero_count_warn(self):
        c = bc._judge_step2_user_threshold_metrics(_value("0"), None)
        assert c["status"] == "warn"
        assert c["detail"] == "0 user_threshold series found"

    def test_empty_fail(self):
        c = bc._judge_step2_user_threshold_metrics([], None)
        assert c["status"] == "fail"
        assert "caller_error" not in c


class TestJudgeStep3RulePacksLoaded:
    @pytest.mark.parametrize("answer", [
        {"status": "error", "error": "bad_data"},
        {"status": "success", "data": {}},
        {"status": "success", "data": None},
        # #3331: Prometheus always writes `rules`; a group without it is malformed
        {"status": "success", "data": {"groups": [{"name": "mariadb-alerts"}]}},
        {"status": "success", "data": {"groups": [{"name": None, "rules": []}]}},
        {"status": "success", "data": {"groups": [{"name": "mariadb-alerts", "rules": [{"lastError": 1}]}]}},
        [],
    ], ids=["status-error", "no-groups", "data-null", "no-rules", "name-null", "lastError-int", "list-body"])
    def test_rules_not_read_are_a_caller_error(self, answer):
        """#3133 batch 4: check_prometheus reads the rules through
        prometheus_rules. An error status or no groups used to read as "No
        Dynamic Alerting rule groups found" (exit 1); the rest crashed."""
        mock_resp = MagicMock()
        mock_resp.read.return_value = b"OK"
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)
        with patch("urllib.request.urlopen", return_value=mock_resp):
            with _patch_http(_mock_http_get_json({"/api/v1/rules": (answer, None)})):
                with patch.object(bc, "query_prometheus", side_effect=_mock_query_prometheus({})):
                    checks = bc.check_prometheus(_args())
        step3 = next(c for c in checks if c["check"] == "step3_rule_packs_loaded")
        assert (step3["status"], step3.get("caller_error")) == ("fail", True), step3
        # the lib's reading, not any failure: a reverted tool reaching the
        # faked urlopen would fail too, on a JSON decode error
        assert "malformed Prometheus response" in step3["detail"] or "bad_data" in step3["detail"], step3

    def test_err_caller_error(self):
        c = bc._judge_step3_rule_packs_loaded(None, "rules boom")
        assert c["status"] == "fail"
        assert c["caller_error"] is True
        assert c["detail"] == "Rules API failed: rules boom"

    def test_da_groups_pass(self):
        data = {"status": "success", "data": {"groups": [
            {"name": "mariadb-alerts", "rules": [{"name": "r1", "lastError": ""},
                                                 {"name": "r2", "lastError": ""}]},
        ]}}
        c = bc._judge_step3_rule_packs_loaded(data["data"]["groups"], None)
        assert c["status"] == "pass"
        assert c["detail"] == "1 rule groups, 2 rules"

    def test_eval_errors_warn(self):
        data = {"status": "success", "data": {"groups": [
            {"name": "redis-alerts", "rules": [{"name": "r1", "lastError": "kaboom"}]},
        ]}}
        c = bc._judge_step3_rule_packs_loaded(data["data"]["groups"], None)
        assert c["status"] == "warn"
        assert c["detail"] == "1 rule groups, 1 rules, 1 evaluation error(s)"

    def test_oversized_last_error_stays_out_of_detail(self):
        """A huge lastError must not leak into the check detail.

        The per-rule messages are collected internally with lastError[:40]
        truncation but only COUNTED in the emitted detail — lock that
        boundary so a refactor doesn't start dumping raw errors."""
        data = {"status": "success", "data": {"groups": [
            {"name": "redis-alerts", "rules": [{"name": "r1", "lastError": "E" * 200}]},
        ]}}
        c = bc._judge_step3_rule_packs_loaded(data["data"]["groups"], None)
        assert c["status"] == "warn"
        assert c["detail"] == "1 rule groups, 1 rules, 1 evaluation error(s)"
        assert "E" * 41 not in c["detail"]

    def test_group_set_is_the_shipped_packs_groups(self):
        """The exact-match set is the group names of the shipped packs: a
        pack that adds or renames a group turns this red. The compiled
        custom-alert example is read too: a deployment's own compiled rules
        carry its group names."""
        import _lib_consumer_read as cr
        shipped = {g["name"]
                   for pack in cr.source_and_example_packs(Path(__file__).resolve().parents[2])
                   for doc in cr.any_yaml_documents(str(pack)) if isinstance(doc, dict)
                   for g in doc.get("groups", [])}
        assert bc.DA_RULE_GROUPS == shipped

    def test_unprefixed_platform_group_counted_customer_group_not(self):
        """A pack group with no pack word in its name (tenant-liveness) is
        the platform's; a customer group whose name holds one (my-redis-
        thresholds) is not, and its evaluation error is not ours."""
        groups = [
            {"name": "tenant-liveness", "rules": [{"name": "r1", "lastError": "boom"}]},
            {"name": "my-redis-thresholds", "rules": [{"name": "c1", "lastError": "theirs"},
                                                      {"name": "c2", "lastError": ""}]},
        ]
        c = bc._judge_step3_rule_packs_loaded(groups, None)
        assert c["status"] == "warn"
        assert c["detail"] == "1 rule groups, 1 rules, 1 evaluation error(s)"

    def test_no_da_groups_fail(self):
        data = {"status": "success", "data": {"groups": [{"name": "unrelated", "rules": []}]}}
        c = bc._judge_step3_rule_packs_loaded(data["data"]["groups"], None)
        assert c["status"] == "fail"
        assert "caller_error" not in c
        assert c["detail"] == "No Dynamic Alerting rule groups found"


class TestJudgeStep3bRecordingRulesOutput:
    def test_err_is_caller_error_fail(self):
        """#3133: a query error is a failed check — it used to append none."""
        c = bc._judge_step3b_recording_rules_output(None, "boom")
        assert (c["status"], c.get("caller_error")) == ("fail", True)

    def test_positive_count_pass(self):
        c = bc._judge_step3b_recording_rules_output(_value("5"), None)
        assert c["status"] == "pass"
        assert "5 tenant:* recording rule" in c["detail"]

    def test_zero_count_warn(self):
        c = bc._judge_step3b_recording_rules_output(_value("0"), None)
        assert c["status"] == "warn"

    def test_empty_results_warn(self):
        c = bc._judge_step3b_recording_rules_output([], None)
        assert c["status"] == "warn"
        assert "may not have evaluated yet" in c["detail"]


class TestJudgeE2eVectorMatching:
    def test_err_is_caller_error_fail(self):
        c = bc._judge_e2e_vector_matching(None, "boom")
        assert (c["status"], c.get("caller_error")) == ("fail", True)

    def test_positive_count_pass(self):
        c = bc._judge_e2e_vector_matching(_value("3"), None)
        assert c["status"] == "pass"
        assert c["detail"] == "3 tenant(s) have threshold normalization output"

    def test_zero_count_warn(self):
        c = bc._judge_e2e_vector_matching(_value("0"), None)
        assert c["status"] == "warn"

    def test_empty_results_warn(self):
        c = bc._judge_e2e_vector_matching([], None)
        assert c["status"] == "warn"


class TestJudgeStep3cMysqlMaxConnections:
    """#3778: the connection-usage ratio divides by max_connections; an
    instance without it drops out and its connection alerts never fire."""

    def test_no_mysql_series_skips(self):
        c = bc._judge_step3c_mysql_max_connections([], None, None, None)
        assert c["status"] == "skip"

    def test_every_instance_has_max_connections_passes(self):
        c = bc._judge_step3c_mysql_max_connections(_value("3"), None, [], None)
        assert c["status"] == "pass"
        assert "3 MariaDB instance(s)" in c["detail"]

    def test_missing_max_connections_warns_and_names_the_collector(self):
        c = bc._judge_step3c_mysql_max_connections(_value("3"), None, _value("2"), None)
        assert c["status"] == "warn"
        assert "2 of 3" in c["detail"]
        assert "global_variables" in c["detail"]
        assert "mysql_global_variables_max_connections" in c["detail"]

    @pytest.mark.parametrize("leg", ["present", "missing"])
    def test_a_query_not_answered_is_a_caller_error(self, leg):
        args = ([], "boom", None, None) if leg == "present" else (_value("3"), None, None, "boom")
        c = bc._judge_step3c_mysql_max_connections(*args)
        assert (c["status"], c.get("caller_error")) == ("fail", True)

    def test_missing_query_mirrors_the_rule_denominator(self):
        """The follow-up asks exactly what the rule drops: no max_connections
        series, or one that reads 0 (rule-pack-mariadb.yaml `> 0`)."""
        text = (Path(__file__).resolve().parents[2] / "rule-packs"
                / "rule-pack-mariadb.yaml").read_text(encoding="utf-8")
        denominator = f"({_lib_tenant_read.read('mysql_global_variables_max_connections')} > 0)"
        assert f"/ {denominator}" in text
        assert f"unless {denominator}" in \
            bc.MYSQL_NO_MAX_CONNECTIONS_QUERY

    def test_orchestrator_warns_when_mysql_lacks_max_connections(self):
        def _query(prom_url, promql):
            if promql == bc.MYSQL_PRESENT_QUERY:
                return _value("2"), None
            if promql == bc.MYSQL_NO_MAX_CONNECTIONS_QUERY:
                return _value("2"), None
            return [], None
        mock_resp = MagicMock()
        mock_resp.read.return_value = b"OK"
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)
        with patch("urllib.request.urlopen", return_value=mock_resp):
            with _patch_http(_mock_http_get_json(
                    {"rules": ({"status": "success", "data": {"groups": []}}, None)})):
                with patch.object(bc, "query_prometheus", side_effect=_query):
                    checks = bc.check_prometheus(_args())
        c = next(c for c in checks if c["check"] == "step3c_mysql_max_connections")
        assert c["status"] == "warn"


class TestJudgeStep4DiskRecipePrereq:
    def test_err_caller_error(self):
        c = bc._judge_step4_disk_recipe_prereq(None, "boom", None, None, None)
        assert c["status"] == "fail"
        assert c["caller_error"] is True

    def test_no_declaring_skip(self):
        c = bc._judge_step4_disk_recipe_prereq([], None, None, None, None)
        assert c["status"] == "skip"
        assert "step N/A" in c["detail"]

    def test_arriving_err_caller_error(self):
        c = bc._judge_step4_disk_recipe_prereq(
            _tenants("db-a"), None, None, "vol timeout", _tenants("db-a"))
        assert (c["status"], c.get("caller_error")) == ("fail", True)

    def test_running_err_caller_error(self):
        c = bc._judge_step4_disk_recipe_prereq(
            _tenants("db-a"), None, _tenants("db-a"), None, None, "run timeout")
        assert (c["status"], c.get("caller_error")) == ("fail", True)
        assert c["detail"] == "Query failed: run timeout"

    def test_no_running_candidates_warn(self):
        c = bc._judge_step4_disk_recipe_prereq(
            _tenants("db-a", "db-b"), None, [], None, [])
        assert c["status"] == "warn"
        assert "running pods yet" in c["detail"]

    def test_platform_wide_fail(self):
        c = bc._judge_step4_disk_recipe_prereq(
            _tenants("db-a", "db-b"), None, [], None, _tenants("db-a", "db-b"))
        assert c["status"] == "fail"
        assert "NO" in c["detail"]
        assert "caller_error" not in c  # a real absence, not a transport error

    def test_partial_missing_warn(self):
        c = bc._judge_step4_disk_recipe_prereq(
            _tenants("db-a", "db-b"), None, _tenants("db-a"), None, _tenants("db-a", "db-b"))
        assert c["status"] == "warn"
        assert "db-b" in c["detail"]

    def test_all_attributed_pass(self):
        c = bc._judge_step4_disk_recipe_prereq(
            _tenants("db-a"), None, _tenants("db-a"), None, _tenants("db-a"))
        assert c["status"] == "pass"

    def test_running_guard_excludes_unstarted(self):
        """db-b declared but not running → excluded from candidates → pass."""
        c = bc._judge_step4_disk_recipe_prereq(
            _tenants("db-a", "db-b"), None, _tenants("db-a"), None, _tenants("db-a"))
        assert c["status"] == "pass"

    def test_arriving_err_truncated_to_60(self):
        c = bc._judge_step4_disk_recipe_prereq(
            _tenants("db-a"), None, None, "E" * 200, _tenants("db-a"))
        assert c["detail"] == "Query failed: " + "E" * 60

    def test_missing_join_capped_at_10(self):
        many = ["db-%02d" % i for i in range(16)]
        c = bc._judge_step4_disk_recipe_prereq(
            _tenants(*many), None, _tenants(many[0]), None, _tenants(*many))
        assert c["status"] == "warn"
        # 15 missing tenants but only the first 10 (sorted) are joined
        assert c["detail"].count("db-") == 10


class TestJudgeStep5DiskIopsRecipePrereq:
    def test_err_caller_error(self):
        c = bc._judge_step5_disk_iops_recipe_prereq(None, "boom", None, None, None)
        assert c["status"] == "fail"
        assert c["caller_error"] is True

    def test_no_declaring_skip(self):
        c = bc._judge_step5_disk_iops_recipe_prereq([], None, None, None, None)
        assert c["status"] == "skip"
        assert "container_fs_*" in c["detail"]

    def test_arriving_err_caller_error(self):
        c = bc._judge_step5_disk_iops_recipe_prereq(
            _tenants("db-a"), None, None, "cfs timeout", _tenants("db-a"))
        assert (c["status"], c.get("caller_error")) == ("fail", True)

    def test_running_err_caller_error(self):
        c = bc._judge_step5_disk_iops_recipe_prereq(
            _tenants("db-a"), None, _tenants("db-a"), None, None, "run timeout")
        assert (c["status"], c.get("caller_error")) == ("fail", True)

    def test_no_running_candidates_warn(self):
        c = bc._judge_step5_disk_iops_recipe_prereq(
            _tenants("db-a", "db-b"), None, [], None, [])
        assert c["status"] == "warn"
        assert "running pods yet" in c["detail"]

    def test_blkio_bypass_fail(self):
        c = bc._judge_step5_disk_iops_recipe_prereq(
            _tenants("db-a", "db-b"), None, [], None, _tenants("db-a", "db-b"))
        assert c["status"] == "fail"
        assert "blkio" in c["detail"]

    def test_partial_missing_warn(self):
        c = bc._judge_step5_disk_iops_recipe_prereq(
            _tenants("db-a", "db-b"), None, _tenants("db-a"), None, _tenants("db-a", "db-b"))
        assert c["status"] == "warn"
        assert "db-b" in c["detail"]

    def test_all_attributed_pass(self):
        c = bc._judge_step5_disk_iops_recipe_prereq(
            _tenants("db-a"), None, _tenants("db-a"), None, _tenants("db-a"))
        assert c["status"] == "pass"

    def test_arriving_err_truncated_to_60(self):
        c = bc._judge_step5_disk_iops_recipe_prereq(
            _tenants("db-a"), None, None, "E" * 200, _tenants("db-a"))
        assert c["detail"] == "Query failed: " + "E" * 60

    def test_missing_join_capped_at_10(self):
        many = ["db-%02d" % i for i in range(16)]
        c = bc._judge_step5_disk_iops_recipe_prereq(
            _tenants(*many), None, _tenants(many[0]), None, _tenants(*many))
        assert c["status"] == "warn"
        # 15 missing tenants but only the first 10 (sorted) are joined
        assert c["detail"].count("db-") == 10


class TestCheckPrometheusControlFlow:
    """Orchestrator-level guards: the refactor must preserve the Step-0 early
    return and the append-nothing-on-error of Steps 3b / E2E."""

    def test_step0_unreachable_early_returns_single_element(self):
        """Prometheus down → exactly ONE check appended, then return (no later
        step runs). Regression for the early-return short-circuit."""
        with patch("urllib.request.urlopen", side_effect=OSError("refused")):
            checks = bc.check_prometheus(_args())
        assert len(checks) == 1
        assert checks[0]["check"] == "prometheus_reachable"
        assert checks[0]["status"] == "fail"
        assert checks[0]["caller_error"] is True

    def test_every_step_reports_a_query_error(self):
        """#3133: when every query errors, every step is a failed check — Steps
        3b and E2E used to append none, leaving the report."""
        mock_resp = MagicMock()
        mock_resp.read.return_value = b"OK"
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)

        def _all_err(prom_url, promql):
            return None, "query error"

        with patch("urllib.request.urlopen", return_value=mock_resp):
            with _patch_http(lambda url, **_kw: (None, "err")):
                with patch.object(bc, "query_prometheus", side_effect=_all_err):
                    checks = bc.check_prometheus(_args())
        by_name = {c["check"]: c for c in checks}
        for name in ("step1_tenant_label", "step2_threshold_exporter_scrape",
                     "step2_user_threshold_metrics", "step3_recording_rules_output",
                     "e2e_vector_matching", "step4_disk_recipe_prereq",
                     "step5_disk_iops_recipe_prereq"):
            assert by_name[name].get("caller_error") is True, name


# ---------------------------------------------------------------------------
# Inhibit-rule semantic analysis (#1132 防再犯)
# ---------------------------------------------------------------------------
class TestSourcePinnedAlertname:
    """The one bit of matcher reading unique to the live layer (identifying which
    firing alerts are a rule's source). The structural gate-predicate is NOT
    tested here — it lives in _grar_validate.py (the generator's single
    implementation) and is covered by test_generate_routes_orchestration.py::
    TestEqualLabelGatedInvariant, which this check now reuses."""

    @pytest.mark.parametrize("rule,expected", [
        ({"source_matchers": ['alertname = "Sentinel"']}, "Sentinel"),
        ({"source_matchers": ['alertname="Sentinel"']}, "Sentinel"),   # no spaces
        ({"source_match": {"alertname": "Sentinel"}}, "Sentinel"),
        ({"source_matchers": ['severity = "critical"']}, None),   # not alertname-pinned
        ({"source_matchers": ['alertname =~ "S.*"']}, None),      # regex, not exact
        ({"source_matchers": ['alertname != "X"']}, None),        # negation, not a pin
        ({"source_matchers": 'not-a-list'}, None),                # malformed
        ({}, None),
    ])
    def test_source_pinned_alertname(self, rule, expected):
        assert bc._source_pinned_alertname(rule) == expected


class TestJudgeInhibitSemantics:
    """The verdict combining structural gates with live-alert confirmation."""

    # Live alert label-key sets, keyed by alertname.
    ABN = {
        "TenantSeverityDedupEnabled": [{"alertname", "severity", "component", "tenant"}],
        "TenantSilentWarning":        [{"alertname", "severity", "component", "tenant"}],
        "CustomRecipeSilent":         [{"alertname", "severity", "component", "tenant", "name"}],
    }

    def _judge(self, rules, abn):
        return bc._judge_inhibit_semantics(rules, abn)

    def test_confirmed_trap_warns(self):
        # #1132: sentinel source firing, cannot carry metric_group used in equal.
        rules = [{
            "source_matchers": ['alertname = "TenantSeverityDedupEnabled"'],
            "target_matchers": ['severity = "warning"'],
            "equal": ["tenant", "metric_group"],
        }]
        r = self._judge(rules, self.ABN)
        assert r["status"] == "warn"
        assert "metric_group" in r["detail"]
        assert "#1132" in r["detail"]

    def test_fully_gated_rule_passes_clean(self):
        rules = [{
            "source_matchers": ['severity="critical"', 'metric_group=~".+"', 'tenant="db-a"'],
            "target_matchers": ['severity="warning"', 'metric_group=~".+"', 'tenant="db-a"'],
            "equal": ["metric_group"],
        }]
        r = self._judge(rules, self.ABN)
        assert r["status"] == "pass"

    def test_silent_mode_verified_safe_no_false_warn(self):
        # equal:[tenant] ungated, but the sentinel source DOES carry tenant.
        rules = [{
            "source_matchers": ['alertname = "TenantSilentWarning"'],
            "target_matchers": ['severity = "warning"'],
            "equal": ["tenant"],
        }]
        assert self._judge(rules, self.ABN)["status"] == "pass"

    def test_custom_silent_verified_safe_no_false_warn(self):
        # equal:[tenant,name] ungated; source carries both -> no false positive.
        rules = [{
            "source_matchers": ['alertname = "CustomRecipeSilent"'],
            "target_matchers": ['component = "custom"'],
            "equal": ["tenant", "name"],
        }]
        assert self._judge(rules, self.ABN)["status"] == "pass"

    def test_unverified_when_no_alert_data_is_advisory_not_warn(self):
        rules = [{
            "source_matchers": ['alertname = "TenantSeverityDedupEnabled"'],
            "target_matchers": ['severity = "warning"'],
            "equal": ["tenant", "metric_group"],
        }]
        r = self._judge(rules, None)
        assert r["status"] == "pass"          # advisory only, never fails exit code
        assert "Advisory" in r["detail"]

    def test_unverified_when_source_not_firing(self):
        rules = [{
            "source_matchers": ['alertname = "TenantSeverityDedupEnabled"'],
            "target_matchers": ['severity = "warning"'],
            "equal": ["tenant", "metric_group"],
        }]
        abn_without_sentinel = {k: v for k, v in self.ABN.items()
                                if k != "TenantSeverityDedupEnabled"}
        assert self._judge(rules, abn_without_sentinel)["status"] == "pass"

    def test_non_alertname_pinned_source_is_unverified(self):
        # try-local fixed form: tenant ungated, source is severity=critical (not pinned).
        rules = [{
            "source_matchers": ['severity = "critical"', 'metric_group =~ ".+"'],
            "target_matchers": ['severity = "warning"', 'metric_group =~ ".+"'],
            "equal": ["tenant", "metric_group"],
        }]
        r = self._judge(rules, self.ABN)
        assert r["status"] == "pass"
        assert "tenant" in r["detail"]

    def test_non_dict_rules_are_skipped(self):
        # Degenerate config parsed to a bare string element.
        r = self._judge(["...", 42, None], self.ABN)
        assert r["status"] == "warn"
        assert "No parseable" in r["detail"]

    def test_no_alert_data_reason_distinguished_from_not_firing(self):
        # When there is NO alert data at all, the advisory must not claim the
        # source "not firing" (we cannot know); it says "no live alert data".
        rules = [{
            "source_matchers": ['alertname = "TenantSeverityDedupEnabled"'],
            "target_matchers": ['severity = "warning"'],
            "equal": ["metric_group"],
        }]
        r = self._judge(rules, None)
        assert r["status"] == "pass"
        assert "no live alert data" in r["detail"]
        assert "not firing" not in r["detail"]

    @pytest.mark.parametrize("malformed", [
        42,                                                  # inhibit_rules not a list
        [{"equal": 42, "source_matchers": ['a="b"']}],       # equal not a list
        [{"equal": ["x"], "source_matchers": 42}],           # matchers not a list
        [{"equal": ["x"], "source_matchers": "sev=1"}],      # matchers a bare string
    ])
    def test_malformed_rule_shapes_do_not_crash(self, malformed):
        # A live AM cannot emit these (it validates on load), but the judge must
        # degrade rather than raise — symmetry with the config-envelope hardening.
        r = self._judge(malformed, self.ABN)   # must not raise
        assert r["status"] in ("warn", "pass")

    def test_confirmed_when_only_some_source_instances_lack_label(self):
        # The core is `any`: a trap exists if EVEN ONE firing instance of the
        # source lacks the equal-label. Two TenantSeverityDedupEnabled instances,
        # one carrying metric_group and one not -> must still warn. Pins the
        # conservative `any` (an `all` regression would pass this to "safe").
        abn = {"TenantSeverityDedupEnabled": [
            {"alertname", "severity", "tenant", "metric_group"},  # this one carries it
            {"alertname", "severity", "tenant"},                  # this one does NOT
        ]}
        rules = [{
            "source_matchers": ['alertname = "TenantSeverityDedupEnabled"'],
            "target_matchers": ['severity = "warning"'],
            "equal": ["metric_group"],
        }]
        r = self._judge(rules, abn)
        assert r["status"] == "warn"
        assert "metric_group" in r["detail"]

    def test_confirmed_wins_over_unverified(self):
        rules = [
            {  # confirmed trap
                "source_matchers": ['alertname = "TenantSeverityDedupEnabled"'],
                "target_matchers": ['severity = "warning"'],
                "equal": ["metric_group"],
            },
            {  # unverified
                "source_matchers": ['severity = "critical"'],
                "target_matchers": ['severity = "warning"'],
                "equal": ["tenant"],
            },
        ]
        r = self._judge(rules, self.ABN)
        assert r["status"] == "warn"
        assert "Unverified" in r["detail"]   # unverified surfaced alongside the warn


class TestCheckAlertmanagerInhibitSemantics:
    """End-to-end wiring of the semantic check through check_alertmanager.

    #3206: the running config is read by Alertmanager's own loader (da-read),
    which refuses a config without a route — so every config here carries
    one (`_ROUTE`), or the semantic check would be the loader's refusal."""

    _ROUTE = "route:\n  receiver: default\nreceivers:\n  - name: default\n"

    def _run(self, config_yaml, alerts):
        mock_resp = MagicMock()
        mock_resp.read.return_value = b"OK"
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)
        mapping = {
            "status": ({"config": {"original": config_yaml}}, None),
            "alerts": (alerts, None),
            "silences": ([], None),
        }
        with patch("urllib.request.urlopen", return_value=mock_resp):
            with _patch_http(_mock_http_get_json(mapping)):
                checks = bc.check_alertmanager(_args())
        return {c["check"]: c for c in checks}

    def test_confirmed_1132_trap_surfaces_as_warn(self):
        config = self._ROUTE + (
            "inhibit_rules:\n"
            "  - source_matchers: ['alertname=\"TenantSeverityDedupEnabled\"']\n"
            "    target_matchers: ['severity=\"warning\"']\n"
            "    equal: ['tenant', 'metric_group']\n"
        )
        alerts = [{"labels": {"alertname": "TenantSeverityDedupEnabled",
                              "severity": "none", "tenant": "db-a"}}]  # no metric_group
        checks = self._run(config, alerts)
        assert checks["alertmanager_inhibit_semantics"]["status"] == "warn"
        assert "metric_group" in checks["alertmanager_inhibit_semantics"]["detail"]

    def test_no_inhibit_rules_skips_semantic_check(self):
        checks = self._run(self._ROUTE, [])
        assert "alertmanager_inhibit_semantics" not in checks
        # the presence check still fires
        assert checks["alertmanager_inhibit_rules"]["status"] == "warn"

    def test_unparseable_config_warns(self):
        # Substring check sees "inhibit_rules" but the YAML is malformed.
        bad = "inhibit_rules:\n  - source_matchers: ['a: b: c'\n    equal: [\n"
        checks = self._run(bad, [])
        sem = checks.get("alertmanager_inhibit_semantics")
        assert sem is not None and sem["status"] == "warn"
        assert "loader refuses" in sem["detail"]

    def test_a_config_alertmanager_refuses_warns_in_its_words(self):
        """#3206: well-formed YAML Alertmanager's loader refuses (no route) is
        not analyzed — PyYAML used to read it and judge its inhibit rules."""
        config = ("inhibit_rules:\n"
                  "  - source_matchers: ['severity=\"critical\"']\n"
                  "    target_matchers: ['severity=\"warning\"']\n"
                  "    equal: ['tenant']\n")
        sem = self._run(config, [])["alertmanager_inhibit_semantics"]
        assert sem["status"] == "warn"
        # #3703: da-read's fixed sentence, not the loader's reason.
        assert "refused by Alertmanager's config loader (its reason is not printed" in sem["detail"]

    def test_inhibit_rules_are_alertmanagers_reading(self):
        """#3206: a matcher Alertmanager normalizes (spaces, quotes) is judged
        as Alertmanager reads it."""
        config = self._ROUTE + (
            "inhibit_rules:\n"
            "  - source_matchers: ['alertname = TenantSeverityDedupEnabled']\n"
            "    target_matchers: ['severity=\"warning\"']\n"
            "    equal: ['tenant', 'metric_group']\n")
        alerts = [{"labels": {"alertname": "TenantSeverityDedupEnabled",
                              "severity": "none", "tenant": "db-a"}}]
        sem = self._run(config, alerts)["alertmanager_inhibit_semantics"]
        assert sem["status"] == "warn" and "metric_group" in sem["detail"]

    def test_no_da_read_is_a_failed_check(self, monkeypatch):
        """#3206: without da-read there is no reading — a failed check
        (caller error), never a silent skip or a PyYAML fallback."""
        monkeypatch.setenv("DA_READ_BINARY", "/nonexistent/da-read")
        sem = self._run(self._ROUTE, [])["alertmanager_inhibit_semantics"]
        assert sem["status"] == "fail" and sem["caller_error"] is True
        assert "da-read" in sem["detail"] or "nonexistent" in sem["detail"]

    @staticmethod
    def _fake_da_read(tmp_path, monkeypatch, body: str) -> None:
        script = tmp_path / "fake-da-read"
        script.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
        script.chmod(0o755)
        monkeypatch.setenv("DA_READ_BINARY", str(script))

    def test_a_crashed_da_read_is_a_caller_error_not_a_refusal(self, tmp_path, monkeypatch):
        """CodeRabbit on #3407: stderr alone is no refusal. A da-read that
        exits 3 with a reason is no answer about the config — a failed check
        (exit 2), not the warn a refusal is."""
        self._fake_da_read(tmp_path, monkeypatch, "echo 'boom' >&2; exit 3")
        sem = self._run(self._ROUTE, [])["alertmanager_inhibit_semantics"]
        assert sem["status"] == "fail" and sem["caller_error"] is True

    def test_a_go_panic_is_a_caller_error_not_a_refusal(self, tmp_path, monkeypatch):
        """A Go panic also exits 2 with stderr; it is not the loader's answer."""
        self._fake_da_read(tmp_path, monkeypatch,
                           "echo 'panic: runtime error' >&2; echo 'goroutine 1' >&2; exit 2")
        sem = self._run(self._ROUTE, [])["alertmanager_inhibit_semantics"]
        assert sem["status"] == "fail" and sem["caller_error"] is True

    def test_a_da_read_that_does_not_finish_is_a_caller_error(self, tmp_path, monkeypatch):
        self._fake_da_read(tmp_path, monkeypatch, "echo 'slow' >&2; exec sleep 5")
        monkeypatch.setattr(bc._lib_consumer_read, "TIMEOUT_SECONDS", 0.5)
        sem = self._run(self._ROUTE, [])["alertmanager_inhibit_semantics"]
        assert sem["status"] == "fail" and sem["caller_error"] is True

    def test_exit_2_with_a_reason_is_the_refusal_path(self, tmp_path, monkeypatch):
        """rc 2 with the refusal document and the loader's reason is a refusal:
        the named warn. The same reason without the document is no answer
        (#3943): a failed check."""
        reason = "echo 'da-read: <stdin>: no route provided in config' >&2; exit 2"
        self._fake_da_read(tmp_path, monkeypatch,
                           "echo '{\"answer\": \"refused\"}'; " + reason)
        sem = self._run(self._ROUTE, [])["alertmanager_inhibit_semantics"]
        assert sem["status"] == "warn" and "caller_error" not in sem
        assert "loader refuses" in sem["detail"] and "no route" in sem["detail"]
        self._fake_da_read(tmp_path, monkeypatch, reason)
        sem = self._run(self._ROUTE, [])["alertmanager_inhibit_semantics"]
        assert sem["status"] == "fail" and sem["caller_error"] is True

    def test_malformed_status_payload_is_a_caller_error(self):
        """#3133 batch 4: a status answer that is not read (config null or not
        an object, original not a string, a non-object body) is a failed
        check — it used to degrade to "No tenant routing found" (warn, exit 0)."""
        mock_resp = MagicMock()
        mock_resp.read.return_value = b"OK"
        mock_resp.__enter__ = lambda s: s
        mock_resp.__exit__ = MagicMock(return_value=False)
        for body in ({"config": {"original": {"not": "a string"}}}, {"config": None},
                     {"config": "just a string"}, [], {}, {"config": {}}):
            mapping = {
                "status": (body, None),
                "alerts": ([], None),
                "silences": ([], None),
            }
            with patch("urllib.request.urlopen", return_value=mock_resp):
                with _patch_http(_mock_http_get_json(mapping)):
                    checks = bc.check_alertmanager(_args())
            by = {c["check"]: c for c in checks}
            assert by["alertmanager_config"]["status"] == "fail", body
            assert by["alertmanager_config"]["caller_error"] is True, body
            assert "malformed Alertmanager response" in by["alertmanager_config"]["detail"], body
            assert "alertmanager_tenant_routes" not in by, body


# ---------------------------------------------------------------------------
# #3133: answers are read by the lib — only HTTP is faked here, so the shape
# check, the count reading and the Alertmanager readers all run for real.
# ---------------------------------------------------------------------------
def _healthy():
    resp = MagicMock()
    resp.read.return_value = b"OK"
    resp.__enter__ = lambda s: s
    resp.__exit__ = MagicMock(return_value=False)
    return resp


def _vector(*samples):
    return ({"status": "success", "data": {"resultType": "vector", "result": [
        {"metric": {"tenant": f"db-{i}"}, "value": [1, v]} for i, v in enumerate(samples)]}},
        None)


class TestAnswersReadByTheLib:
    def _prometheus(self, answer_for):
        import urllib.parse as up

        def _get(url, **_kw):
            if "/api/v1/rules" in url:
                return {"status": "success", "data": {"groups": []}}, None
            q = up.parse_qs(up.urlsplit(url).query).get("query", [""])[0]
            return answer_for(q)
        with patch("urllib.request.urlopen", return_value=_healthy()):
            with _patch_http(_get):
                return {c["check"]: c for c in bc.check_prometheus(_args())}

    @pytest.mark.parametrize("value", ["NaN", "+Inf"])
    def test_a_count_that_is_not_finite_is_a_caller_error(self, value):
        """It used to crash on int(float('nan'))."""
        checks = self._prometheus(
            lambda q: _vector(value) if q == bc.THRESHOLD_ROWS_QUERY else _vector())
        c = checks["step2_user_threshold_metrics"]
        assert (c["status"], c.get("caller_error")) == ("fail", True)
        assert c["detail"].startswith(
            f"Query failed: malformed Prometheus response: result[0] is [1, '{value}']")

    def test_a_malformed_answer_is_a_caller_error(self):
        """A success body without a readable sample is not "nothing there"."""
        bad = ({"status": "success", "data": {"resultType": "vector",
                                              "result": [{"metric": {}}]}}, None)
        checks = self._prometheus(
            lambda q: bad if "tenant:.*" in q else _vector())
        c = checks["step3_recording_rules_output"]
        assert (c["status"], c.get("caller_error")) == ("fail", True)
        assert c["detail"].startswith(
            "Query failed: malformed Prometheus response: result[0] has neither")

    def test_a_number_sample_is_a_malformed_answer(self):
        """#3304: a sample value written as a JSON number is not what any
        server sends — the query was not answered (it used to count as UP)."""
        checks = self._prometheus(
            lambda q: _vector("1", 1) if q.startswith("up{") else _vector())
        c = checks["step2_threshold_exporter_scrape"]
        assert c["status"] == "fail" and c.get("caller_error"), c
        assert "malformed Prometheus response" in c["detail"], c

    def _alertmanager(self, alerts, silences):
        mapping = {"status": ({"config": {"original": "route: {}"}}, None),
                   "alerts": alerts, "silences": silences}
        with patch("urllib.request.urlopen", return_value=_healthy()):
            with _patch_http(_mock_http_get_json(mapping)):
                return {c["check"]: c for c in bc.check_alertmanager(_args())}

    @pytest.mark.parametrize("answer,defect", [
        ((None, "HTTP 503"), "HTTP 503"),
        (({"alerts": []}, None), "body is not a JSON array"),
        (([{"labels": {"alertname": 1}}], None), "alert[0].labels.alertname"),
    ], ids=["http-error", "not-a-list", "label-not-string"])
    def test_alerts_not_read_are_a_caller_error(self, answer, defect):
        """They used to be a warn, or — not a list — pass as 0 alerts."""
        c = self._alertmanager(answer, ([], None))["alertmanager_alerts"]
        assert (c["status"], c.get("caller_error")) == ("fail", True)
        assert defect in c["detail"]

    @pytest.mark.parametrize("answer,defect", [
        ((None, "HTTP 503"), "HTTP 503"),
        (({}, None), "body is not a JSON array"),
        (([{"status": "active"}], None), "silence[0].status is not an"),
    ], ids=["http-error", "not-a-list", "status-not-object"])
    def test_silences_not_read_are_a_caller_error(self, answer, defect):
        """They used to be a warn (and a non-object status crashed)."""
        c = self._alertmanager(([], None), answer)["alertmanager_silences"]
        assert (c["status"], c.get("caller_error")) == ("fail", True)
        assert defect in c["detail"]

    def test_silences_not_read_end_the_run_at_rc2(self, monkeypatch, capsys):
        mapping = {"status": ({"config": {"original": "route: {}"}}, None),
                   "alerts": ([], None), "silences": (None, "HTTP 503")}
        monkeypatch.setattr(sys, "argv", ["byo_check", "alertmanager", "--json"])
        with patch("urllib.request.urlopen", return_value=_healthy()):
            with _patch_http(_mock_http_get_json(mapping)):
                rc = _exit_code(bc.main)
        assert rc == 2


class TestEveryCountIsReadByTheLib:
    """#3133: each count(...) position refuses a non-finite count by name —
    a caller_error check, not an internal-error crash (review of 4f7e9dd03)."""

    @pytest.mark.parametrize("query,check", [
        (bc.THRESHOLD_ROWS_QUERY, "step2_user_threshold_metrics"),
        ('count(count by(__name__) ({__name__=~"tenant:.*"}))', "step3_recording_rules_output"),
        ("count(tenant:alert_threshold:mysql_connection_usage_percent > 0)", "e2e_vector_matching"),
    ], ids=["step2b", "step3b", "e2e"])
    @pytest.mark.parametrize("value", ["NaN", "+Inf"])
    def test_a_count_that_is_not_finite_is_a_caller_error(self, query, check, value):
        checks = TestAnswersReadByTheLib()._prometheus(
            lambda q: _vector(value) if q == query else _vector())
        assert (checks[check]["status"], checks[check].get("caller_error")) == ("fail", True)


class TestStep1ReadsTheTenantExporterJob:
    """#5267: Step 1 passed on threshold-exporter's own targets."""

    def test_only_threshold_exporter_scraped_is_a_warn(self):
        """A Prometheus whose only targets are threshold-exporter's: a query
        for the tenants' job answers nothing, any looser one answers a row."""
        checks = TestAnswersReadByTheLib()._prometheus(
            lambda q: _vector() if 'job="tenant-exporters"' in q else _vector("2"))
        c = checks["step1_tenant_label"]
        assert c["status"] == "warn"
        assert 'no targets in job "tenant-exporters"' in c["detail"]

    def test_a_failed_query_is_a_caller_error(self):
        checks = TestAnswersReadByTheLib()._prometheus(
            lambda q: (None, "HTTP 503") if q == bc.TENANT_EXPORTER_TARGETS_QUERY
            else _vector("1"))
        c = checks["step1_tenant_label"]
        assert (c["status"], c.get("caller_error")) == ("fail", True)


# ---------------------------------------------------------------------------
# #4097: the running Prometheus says which cluster it is in (ADR-401
# §Contract items 1 and 7) — `global.external_labels.da_cluster`, read by the one reader.
# ---------------------------------------------------------------------------
_CONFIG_SET = ("global:\n  scrape_interval: 15s\n  external_labels:\n    da_cluster: cluster-a\n"
               "scrape_configs: []\n")
_CONFIG_OTHER_LABELS = "global:\n  external_labels:\n    env: prod\n"
_CONFIG_NO_EXTERNAL_LABELS = "global:\n  scrape_interval: 15s\n"
_CONFIG_EMPTY_VALUE = "global:\n  external_labels:\n    da_cluster: \"\"\n"
_CONFIG_BLANK_VALUE = "global:\n  external_labels:\n    da_cluster: '  '\n"
#: `da_cluster` written on a scrape job is not the external label.
_CONFIG_ELSEWHERE = ("global:\n  external_labels:\n    env: prod\nscrape_configs:\n"
                     "  - job_name: db-exporters\n    relabel_configs:\n"
                     "      - target_label: da_cluster\n        replacement: cluster-a\n")


def _config_answer(text):
    return {"status": "success", "data": {"yaml": text}}, None


class TestJudgeExternalTenant:
    """#4434: `tenant` among the running config's external labels is on every
    alert Prometheus sends — every platform alert would carry a tenant."""

    def test_set_fails_and_names_the_value(self):
        c = bc._judge_external_tenant(_CONFIG_SET.replace(
            "da_cluster: cluster-a\n", "da_cluster: cluster-a\n    tenant: db-a\n"))
        assert (c["check"], c["status"]) == ("external_labels_tenant", "fail"), c
        assert "'db-a'" in c["detail"], c

    @pytest.mark.parametrize("text", [_CONFIG_SET, _CONFIG_OTHER_LABELS,
                                      "global:\n  external_labels:\n    tenant: ''\n"],
                             ids=["identity-only", "other", "empty-is-no-label"])
    def test_without_it_passes(self, text):
        assert bc._judge_external_tenant(text)["status"] == "pass"

    @pytest.mark.parametrize("text", [None, "scrape_configs: []\n"], ids=["not-read", "not-a-rendering"])
    def test_a_config_not_read_is_left_to_cluster_identity(self, text):
        assert bc._judge_external_tenant(text) is None


class TestJudgeClusterIdentity:
    def test_set_passes_and_shows_the_value(self):
        assert bc._judge_cluster_identity(_CONFIG_SET, None) == {
            "check": "cluster_identity",
            "status": "pass",
            "detail": "external_labels.da_cluster = cluster-a",
        }

    @pytest.mark.parametrize("config", [
        _CONFIG_OTHER_LABELS, _CONFIG_NO_EXTERNAL_LABELS, _CONFIG_EMPTY_VALUE, _CONFIG_BLANK_VALUE,
        _CONFIG_ELSEWHERE,
    ], ids=["other-labels", "no-external-labels", "empty-value", "blank-value", "elsewhere-in-the-file"])
    def test_no_value_fails_and_says_what_to_add_and_where(self, config):
        c = bc._judge_cluster_identity(config, None)
        assert c == {
            "check": "cluster_identity",
            "status": "fail",
            "detail": "external_labels.da_cluster is not set — add it under "
                      "global.external_labels with this cluster's id (ADR-401)",
        }
        assert "caller_error" not in c  # measured, missing: exit 1, not 2

    def test_not_read_is_a_caller_error_that_says_so(self):
        c = bc._judge_cluster_identity(None, "HTTP 503")
        assert (c["check"], c["status"], c["caller_error"]) == ("cluster_identity", "fail", True)
        assert c["detail"] == ("Config not read (/api/v1/status/config): HTTP 503 — "
                               "external_labels.da_cluster could not be checked")

    @pytest.mark.parametrize("text", ["", "\n", "scrape_configs: []\n", "external_labels:\n  da_cluster: x\n"],
                             ids=["empty", "blank", "no-global", "external-labels-not-under-global"])
    def test_a_text_that_is_not_a_config_rendering_was_not_read(self, text):
        """Prometheus always prints a top-level `global:`; without one the
        answer is not a config — "not read" (exit 2), not "not set" (exit 1)."""
        c = bc._judge_cluster_identity(text, None)
        assert (c["status"], c.get("caller_error")) == ("fail", True), c
        assert c["detail"].startswith("Config not read (/api/v1/status/config): not a Prometheus"), c
        assert "is not set" not in c["detail"]

    def test_an_endpoint_that_does_not_exist_is_a_skip_that_says_where_to_look(self):
        c = bc._judge_cluster_identity(None, "HTTP Error 404: Not Found", True)
        assert c == {
            "check": "cluster_identity",
            "status": "skip",
            "detail": "Not checked: this endpoint does not serve /api/v1/status/config "
                      "(HTTP 404) — a query layer such as Thanos Querier; "
                      "check each Prometheus behind it with "
                      "`da-tools federation-check edge --prometheus <url>`",
        }

    def test_the_command_the_skip_names_is_one_federation_check_takes(self, capsys):
        import entrypoint
        import federation_check as fc
        assert entrypoint.COMMAND_MAP["federation-check"] == "federation_check.py"
        seen = []
        ok = {"check": "edge_prometheus_reachable", "status": "pass", "detail": "ok"}
        with patch.object(fc, "check_edge", side_effect=lambda url: seen.append(url) or [ok]):
            with patch("sys.argv", ["federation_check.py", "edge", "--prometheus", "http://p:9090"]):
                rc = _exit_code(fc.main)
        assert (rc, seen) == (0, ["http://p:9090"])

    def test_the_wording_is_federation_checks(self):
        """One wording, one reader: what `federation-check edge` says."""
        import federation_check as fc
        import _lib_cluster_identity as lib
        assert (bc._judge_cluster_identity(_CONFIG_NO_EXTERNAL_LABELS, None)["detail"]
                == lib.CLUSTER_IDENTITY_UNSET)
        assert bc.external_labels is fc.external_labels is lib.external_labels
        assert bc.cluster_identity is fc.cluster_identity is lib.cluster_identity
        assert bc.CLUSTER_IDENTITY_LABEL == fc.CLUSTER_IDENTITY_LABEL == "da_cluster"

    def test_the_reader_is_the_one_the_judge_calls(self, monkeypatch):
        """A private copy of the reader in byo_check would not see this."""
        seen = []
        monkeypatch.setattr(bc, "external_labels", lambda text: seen.append(text) or {"da_cluster": "x"})
        assert bc._judge_cluster_identity(_CONFIG_OTHER_LABELS, None)["detail"].endswith("= x")
        assert seen == [_CONFIG_OTHER_LABELS]


class TestClusterIdentityInTheRun:
    """check_prometheus reads `/api/v1/status/config` and the result is in the
    report, right after reachability; main()'s exit code follows it."""

    @staticmethod
    def _get(config_answer):
        import urllib.parse as up

        def _get(url, **_kw):
            if "/api/v1/status/config" in url:
                return config_answer
            if "/api/v1/rules" in url:
                return {"status": "success", "data": {"groups": [
                    {"name": "mariadb-alerts", "rules": [{"name": "r", "lastError": ""}]}]}}, None
            q = up.parse_qs(up.urlsplit(url).query).get("query", [""])[0]
            if q == bc.METRICSQL_PROBE:  # what a Prometheus says to MetricsQL
                return {"status": "error", "errorType": "bad_data", "error": "parse error"}, None
            # no disk / IOPS recipe declared, no MariaDB: those steps skip
            if "kubelet_volume_stats" in q or "container_fs" in q or "mysql_global" in q:
                return _vector()
            if q == bc.TENANTS_WITHOUT_METADATA_QUERY:  # every tenant has its row
                return _vector()
            return {"status": "success", "data": {"resultType": "vector", "result": [
                {"metric": {"tenant": "t1"}, "value": [1, "1"]}]}}, None
        return _get

    def _checks(self, config_answer):
        with patch("urllib.request.urlopen", return_value=_healthy()):
            with _patch_http(self._get(config_answer)):
                return bc.check_prometheus(_args())

    def _main(self, config_answer, capsys):
        import json
        with patch("urllib.request.urlopen", return_value=_healthy()):
            with _patch_http(self._get(config_answer)):
                with patch("sys.argv", ["byo_check.py", "prometheus", "--json"]):
                    rc = _exit_code(bc.main)
        out = capsys.readouterr().out
        return rc, (json.loads(out) if out else None)

    def test_it_is_the_second_check_and_asks_the_config_endpoint(self):
        seen = []
        get = self._get(_config_answer(_CONFIG_SET))

        def spy(url, **kw):
            seen.append(url)
            return get(url, **kw)
        with patch("urllib.request.urlopen", return_value=_healthy()):
            with _patch_http(spy):
                checks = bc.check_prometheus(_args())
        assert [c["check"] for c in checks][:4] == [
            "prometheus_reachable", "cluster_identity", "external_labels_tenant",
            "reserved_series"]
        assert "http://localhost:9090/api/v1/status/config" in seen

    def test_set_is_a_pass_and_the_run_exits_0(self, capsys):
        rc, doc = self._main(_config_answer(_CONFIG_SET), capsys)
        by = {c["check"]: c for c in doc["sections"][0]["checks"]}
        assert by["cluster_identity"] == {
            "check": "cluster_identity", "status": "pass",
            "detail": "external_labels.da_cluster = cluster-a"}
        failed = [c for c in by.values() if c["status"] == "fail"]
        assert (rc, doc["status"], failed) == (0, "pass", [])

    @pytest.mark.parametrize("config", [_CONFIG_OTHER_LABELS, _CONFIG_NO_EXTERNAL_LABELS,
                                        _CONFIG_EMPTY_VALUE, _CONFIG_ELSEWHERE],
                             ids=["other-labels", "no-external-labels", "empty-value", "elsewhere"])
    def test_missing_is_the_only_failure_and_the_run_exits_1(self, config, capsys):
        rc, doc = self._main(_config_answer(config), capsys)
        failed = [c for c in doc["sections"][0]["checks"] if c["status"] == "fail"]
        assert [c["check"] for c in failed] == ["cluster_identity"]
        assert "is not set" in failed[0]["detail"] and "caller_error" not in failed[0]
        assert (rc, doc["status"]) == (1, "fail")

    @pytest.mark.parametrize("answer", [
        (None, "HTTP 503"),
        ({"status": "error", "error": "bad_data"}, None),
        ({"status": "success", "data": None}, None),
        ({"status": "success", "data": {"yaml": 5}}, None),
        ([], None),
    ], ids=["transport", "status-error", "data-null", "yaml-int", "list-body"])
    def test_config_not_read_is_a_caller_error_never_a_pass_or_a_gap(self, answer, capsys):
        by = {c["check"]: c for c in self._checks(answer)}
        c = by["cluster_identity"]
        assert (c["status"], c.get("caller_error")) == ("fail", True), c
        assert c["detail"].startswith("Config not read (/api/v1/status/config): "), c
        assert "could not be checked" in c["detail"] and "is not set" not in c["detail"], c
        # … the later steps still ran
        assert by["step1_tenant_label"]["status"] == "pass"
        rc, doc = self._main(answer, capsys)
        assert rc == 2


class TestClusterIdentityOverHttp:
    """The status the server answers with decides, over the real fetch
    (`_lib_prometheus.http_get_json` is not replaced here, only the socket):
    404 on `/api/v1/status/config` is a query layer with no configuration of
    its own — a skip; every other failure is a caller error."""

    @staticmethod
    def _urlopen(config_outcome):
        import io
        import json
        import urllib.error
        get = TestClusterIdentityInTheRun._get(None)

        def urlopen(req, **_kw):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if url.endswith("/-/healthy"):
                return _healthy()
            if "/api/v1/status/config" in url:
                if isinstance(config_outcome, int):
                    raise urllib.error.HTTPError(url, config_outcome, "said the server", {},
                                                 io.BytesIO(b'{"status":"error"}'))
                if isinstance(config_outcome, BaseException):
                    raise config_outcome
                body = config_outcome
            else:
                body = json.dumps(get(url)[0]).encode("utf-8")
            resp = MagicMock()
            resp.read.return_value = body
            resp.__enter__ = lambda s: s
            resp.__exit__ = MagicMock(return_value=False)
            return resp
        return urlopen

    def _main(self, config_outcome, capsys):
        import json
        with patch("urllib.request.urlopen", side_effect=self._urlopen(config_outcome)):
            with patch("sys.argv", ["byo_check.py", "prometheus", "--json"]):
                rc = _exit_code(bc.main)
        out = capsys.readouterr().out
        doc = json.loads(out)
        return rc, doc, {c["check"]: c for c in doc["sections"][0]["checks"]}

    def test_404_is_a_skip_and_does_not_fail_the_run(self, capsys):
        rc, doc, by = self._main(404, capsys)
        c = by["cluster_identity"]
        assert c["status"] == "skip" and "caller_error" not in c, c
        assert "does not serve /api/v1/status/config (HTTP 404)" in c["detail"]
        assert "da-tools federation-check edge --prometheus <url>" in c["detail"]
        assert [x["check"] for x in by.values() if x["status"] == "fail"] == []
        assert (rc, doc["status"]) == (0, "pass")

    def test_404_in_the_text_output_is_the_skip_mark_and_exit_0(self, capsys):
        with patch("urllib.request.urlopen", side_effect=self._urlopen(404)):
            with patch("sys.argv", ["byo_check.py", "prometheus"]):
                rc = _exit_code(bc.main)
        out = capsys.readouterr().out
        line = next(line for line in out.splitlines() if "cluster_identity" in line)
        assert line.lstrip().startswith("⊘ cluster_identity") and "Not checked:" in line
        assert rc == 0 and "Overall: PASS" in out

    @pytest.mark.parametrize("outcome", [
        500, 503, 403, 401,
        TimeoutError("timed out"),
        OSError("connection reset"),
        b"not json",
        b'{"status":"error","error":"bad_data"}',
        b'{"status":"success","data":{}}',
        b'{"status":"success","data":{"yaml":""}}',
        b'{"status":"success","data":{"yaml":"scrape_configs: []\\n"}}',
    ], ids=["500", "503", "403", "401", "timeout", "reset", "invalid-json", "status-error",
            "no-data-yaml", "empty-yaml", "yaml-without-global"])
    def test_every_other_unreadable_outcome_is_a_caller_error(self, outcome, capsys):
        rc, _doc, by = self._main(outcome, capsys)
        c = by["cluster_identity"]
        assert (c["status"], c.get("caller_error")) == ("fail", True), c
        assert c["detail"].startswith("Config not read (/api/v1/status/config): "), c
        assert rc == 2

    @pytest.mark.parametrize("config_outcome", [
        b'{"status":"success","data":{"yaml":""}}', 400], ids=["single-node", "vmselect"])
    @pytest.mark.parametrize("clusters,status,rc", [
        (["cluster-a"], "pass", 0), (["cluster-a", None], "fail", 1),
        (["cluster-a", "cluster-b"], "warn", 0), ([], "warn", 0)],
        ids=["labelled", "some-unlabelled", "two-clusters", "no-up-series"])
    def test_victoriametrics_is_judged_by_its_series(self, config_outcome, clusters, status, rc, capsys):
        """The answers are those of the v1.146.0 binaries' config endpoint."""
        import io
        import json
        import urllib.parse as up
        base = self._urlopen(config_outcome)

        def urlopen(req, **kw):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            q = up.parse_qs(up.urlsplit(url).query).get("query", [""])[0]
            rows = {bc.METRICSQL_PROBE: [{}],
                    bc.CLUSTERS_ON_SERIES_QUERY: [{"da_cluster": c} if c else {} for c in clusters]}.get(q)
            if rows is None:
                return base(req, **kw)
            return io.BytesIO(json.dumps({"status": "success", "data": {"resultType": "vector", "result": [
                {"metric": m, "value": [1, "1"]} for m in rows]}}).encode())
        with patch.object(self, "_urlopen", return_value=urlopen):
            got_rc, _doc, by = self._main(config_outcome, capsys)
        assert (by["cluster_identity"]["status"], got_rc) == (status, rc), by["cluster_identity"]
        assert not {"external_labels_tenant", "reserved_series"} & set(by)

    def test_a_404_on_another_endpoint_is_not_this_skip(self):
        """Only the config endpoint's own 404: the lib says which status."""
        import urllib.error
        import _lib_prometheus

        def urlopen(req, **_kw):
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)
        with patch("urllib.request.urlopen", side_effect=urlopen):
            with pytest.raises(_lib_prometheus.QueryError) as exc:
                _lib_prometheus.prometheus_status_config("http://p:9090")
            _data, err = _lib_prometheus.http_get_json("http://p:9090/api/v1/rules")
        assert exc.value.http_status == 404
        assert err.http_status == 404 and isinstance(err, str)
        assert _lib_prometheus.QueryError("refused").http_status is None


class TestStep6InfraTenantLabel:
    """#4178: cAdvisor's and the kubelet's series name the tenant only as
    `namespace`; a scrape that still writes `tenant` on them is flagged."""

    def test_a_leftover_relabel_is_named_by_job(self):
        c = bc._judge_step6_infra_tenant_label(
            [{"metric": {"job": "kubelet"}, "value": [1, "3"]}], None)
        assert c["status"] == "warn"
        assert "kubelet" in c["detail"] and "remove the namespace→tenant relabel" in c["detail"]

    def test_none_written_passes(self):
        assert bc._judge_step6_infra_tenant_label([], None)["status"] == "pass"

    def test_a_query_error_is_a_caller_error(self):
        c = bc._judge_step6_infra_tenant_label(None, "boom")
        assert (c["status"], c.get("caller_error")) == ("fail", True)

    def test_the_query_reads_both_families_for_a_tenant_label(self):
        q = bc.STALE_INFRA_TENANT_QUERY
        assert 'container_cpu_usage_seconds_total{tenant!=""}' in q
        assert 'kubelet_volume_stats_capacity_bytes{tenant!=""}' in q


class TestStep7TenantMetadata:
    """#5089: a tenant with thresholds and no tenant_metadata_info has no
    Kubernetes alert, and Steps 4 / 5 read it as "not running"."""

    def test_the_tenants_are_named(self):
        c = bc._judge_step7_tenant_metadata([{"metric": {"tenant": "db-b"}, "value": [1, "1"]}], None)
        assert c["status"] == "fail" and "caller_error" not in c
        assert "db-b" in c["detail"] and "tenant_metadata_info" in c["detail"]

    def test_none_missing_passes(self):
        assert bc._judge_step7_tenant_metadata([], None)["status"] == "pass"

    def test_a_query_error_is_a_caller_error(self):
        c = bc._judge_step7_tenant_metadata(None, "boom")
        assert (c["status"], c.get("caller_error")) == ("fail", True)

    def test_the_run_asks_it(self):
        with patch.object(bc, "query_prometheus", return_value=([], None)) as asked, \
                patch("urllib.request.urlopen", return_value=_healthy()), \
                _patch_http(TestClusterIdentityInTheRun._get(_config_answer(_CONFIG_SET))):
            checks = bc.check_prometheus(_args())
        assert "step7_tenant_metadata" in [c["check"] for c in checks]
        assert bc.TENANTS_WITHOUT_METADATA_QUERY in [c.args[1] for c in asked.call_args_list]

    @pytest.mark.skipif(shutil.which("promtool") is None, reason="promtool not on PATH")
    def test_the_query_answers_the_tenants_without_the_row(self, tmp_path):
        (tmp_path / "t.yaml").write_text(json.dumps({"evaluation_interval": "1m", "tests": [{
            "interval": "1m",
            "input_series": [
                {"series": 'user_threshold{tenant="db-a", metric="m"}', "values": "1x5"},
                {"series": 'user_threshold{tenant="db-b", metric="m"}', "values": "1x5"},
                {"series": 'tenant_metadata_info{tenant="db-a"}', "values": "1x5"},
                {"series": 'tenant_metadata_info{tenant="db-c"}', "values": "1x5"}],
            "promql_expr_test": [{"expr": bc.TENANTS_WITHOUT_METADATA_QUERY, "eval_time": "3m",
                                  "exp_samples": [{"labels": '{tenant="db-b"}', "value": 1}]}],
        }]}), encoding="utf-8")
        r = subprocess.run(["promtool", "test", "rules", "t.yaml"], cwd=tmp_path, timeout=60,
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        assert r.returncode == 0, r.stdout + r.stderr


class TestStep8TenantNamespace:
    """#5275: the Kubernetes pack reads only the namespace of the tenant's name;
    a tenant whose Pods run elsewhere has none of its alerts, with no sign."""

    _HERE = [{"metric": {}, "value": [1, "1"]}]

    def test_the_tenants_are_named(self):
        c = bc._judge_step8_tenant_namespace(
            self._HERE, None, [{"metric": {"tenant": "shop"}, "value": [1, "1"]}], None)
        assert c["status"] == "warn" and "shop" in c["detail"]

    def test_none_missing_passes(self):
        assert bc._judge_step8_tenant_namespace(self._HERE, None, [], None)["status"] == "pass"

    def test_no_pod_state_is_a_skip(self):
        assert bc._judge_step8_tenant_namespace([], None, None, None)["status"] == "skip"

    @pytest.mark.parametrize("errors", [("boom", None), (None, "boom")])
    def test_a_query_error_is_a_caller_error(self, errors):
        c = bc._judge_step8_tenant_namespace(self._HERE, errors[0], None, errors[1])
        assert (c["status"], c.get("caller_error")) == ("fail", True)

    @pytest.mark.parametrize("present", [True, False])
    def test_the_run_asks_for_the_tenants_only_where_pod_state_is(self, present):
        def answer(_url, query, *_a, **_k):
            return (self._HERE if present and query == bc.POD_STATE_PRESENT_QUERY else []), None
        with patch.object(bc, "query_prometheus", side_effect=answer) as asked, \
                patch("urllib.request.urlopen", return_value=_healthy()), \
                _patch_http(TestClusterIdentityInTheRun._get(_config_answer(_CONFIG_SET))):
            checks = bc.check_prometheus(_args())
        (got,) = [c for c in checks if c["check"] == "step8_tenant_namespace"]
        assert got["status"] == ("pass" if present else "skip")
        queries = [c.args[1] for c in asked.call_args_list]
        assert (bc.TENANTS_WITHOUT_NAMESPACE_QUERY in queries) is present

    @pytest.mark.skipif(shutil.which("promtool") is None, reason="promtool not on PATH")
    @pytest.mark.parametrize("pods", [
        ['kube_pod_info{namespace="shop", pod="a"}', 'kube_pod_info{namespace="shop", pod="b"}',
         'kube_pod_info{namespace="pay-read", pod="c"}'],
        ['tenant:pod_state_metrics:count{tenant="shop", da_cluster="edge-a"}',
         'tenant:pod_state_metrics:count{tenant="shop", da_cluster="edge-b"}'],
    ], ids=["one cluster: kube_pod_info", "central: the edges' recording"])
    def test_the_queries_answer_on_prometheus(self, tmp_path, pods):
        series = [*pods, 'tenant_metadata_info{tenant="shop", pod="te-0"}',
                  'tenant_metadata_info{tenant="shop", pod="te-1"}',
                  'tenant_metadata_info{tenant="pay", pod="te-0"}']
        (tmp_path / "t.yaml").write_text(json.dumps({"evaluation_interval": "1m", "tests": [{
            "interval": "1m",
            "input_series": [{"series": s, "values": "1x5"} for s in series],
            "promql_expr_test": [
                {"expr": bc.POD_STATE_PRESENT_QUERY, "eval_time": "3m",
                 "exp_samples": [{"labels": "{}", "value": 1}]},
                {"expr": bc.TENANTS_WITHOUT_NAMESPACE_QUERY, "eval_time": "3m",
                 "exp_samples": [{"labels": '{tenant="pay"}', "value": 1}]}],
        }]}), encoding="utf-8")
        r = subprocess.run(["promtool", "test", "rules", "t.yaml"], cwd=tmp_path, timeout=60,
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.skipif(shutil.which("promtool") is None, reason="promtool not on PATH")
def test_every_step_reads_a_declared_namespace_on_prometheus(tmp_path):
    """ADR-402: tenant `shop` owns `shop-prod` and `shop-read`, not `shop`. Steps
    4, 5 and 8 count its Pods and stats there; `other` belongs to no tenant. A
    series that names its tenant keeps it whatever its namespace, as the
    recipe compiler's tenantRead does (#4178)."""
    seen = []

    def answer(_url, query, *_a, **_k):
        seen.append(query)
        if 'component="custom"' in query or query == bc.POD_STATE_PRESENT_QUERY:
            return [{"metric": {"tenant": "shop"}, "value": [1, "1"]}], None
        return [], None
    with patch.object(bc, "query_prometheus", side_effect=answer), \
            patch("urllib.request.urlopen", return_value=_healthy()), \
            _patch_http(TestClusterIdentityInTheRun._get(_config_answer(_CONFIG_SET))):
        bc.check_prometheus(_args())
    joined = [q for q in dict.fromkeys(seen) if bc._JOIN_TENANT in q
              and q != bc.TENANTS_WITHOUT_NAMESPACE_QUERY]
    assert len(joined) == 3, joined  # volume stats, container_fs, running Pods
    series = ['da_tenant_namespace{tenant="shop", tenant_namespace="shop-prod"}',
              'da_tenant_namespace{tenant="shop", tenant_namespace="shop-read"}',
              'tenant_metadata_info{tenant="shop"}', 'tenant_metadata_info{tenant="pay"}']
    for ns in ("shop-prod", "shop-read", "other"):
        series += [f'kube_pod_info{{namespace="{ns}", pod="p"}}',
                   f'kube_pod_status_phase{{namespace="{ns}", pod="p", phase="Running"}}',
                   f'container_fs_reads_total{{namespace="{ns}", pod="p"}}',
                   f'kubelet_volume_stats_available_bytes{{namespace="{ns}"}}']
    named = '{tenant="named", namespace="other"}'
    series += [f"container_fs_reads_total{named}", f"kubelet_volume_stats_available_bytes{named}"]
    pods = 'kube_pod_status_phase'
    (tmp_path / "t.yaml").write_text(json.dumps({"evaluation_interval": "1m", "tests": [{
        "interval": "1m", "input_series": [{"series": s, "values": "1x5"} for s in series],
        "promql_expr_test": [
            *({"expr": q, "eval_time": "3m",
               "exp_samples": [{"labels": '{tenant="shop"}', "value": 2}] + (
                   [] if pods in q else [{"labels": '{tenant="named"}', "value": 1}])}
              for q in joined),
            {"expr": bc.TENANTS_WITHOUT_NAMESPACE_QUERY, "eval_time": "3m",
             "exp_samples": [{"labels": '{tenant="pay"}', "value": 1}]}],
    }]}), encoding="utf-8")
    r = subprocess.run(["promtool", "test", "rules", "t.yaml"], cwd=tmp_path, timeout=60,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert r.returncode == 0, r.stdout + r.stderr
