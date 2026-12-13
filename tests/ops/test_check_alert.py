"""Tests for check_alert.py — Prometheus alert state query.

Audit flagged this as a 0% covered tool. Tests stub http_get_json so
no real Prometheus is contacted.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

_TOOLS_DIR = os.path.join(os.path.dirname(__file__), '..', '..', 'scripts', 'tools', 'ops')
sys.path.insert(0, _TOOLS_DIR)

import check_alert as ca  # noqa: E402
from _lib_exitcodes import CallerError, emit_result, exit_on_crash  # noqa: E402


def _caller_error_exit(call):
    """The exit status of *call* as `run()` reaches it: a CallerError
    (#3617: an rc-2 early exit with no document) ends at the caller-error
    code with its line on stderr."""
    try:
        return emit_result(call())
    except CallerError as exc:
        try:
            exit_on_crash(exc)
        except SystemExit as done:
            return done.code


def _stub_http(monkeypatch, payload, err=None):
    """Replace the HTTP fetch the lib's ``prometheus_alerts`` reads through
    (#3133). A fixture without ``status`` is given ``success``, as every
    answer of Prometheus's API carries one."""
    import _lib_prometheus as lib

    if isinstance(payload, dict) and "status" not in payload:
        payload = {"status": "success", **payload}

    def fake(*args, **kwargs):
        return payload, err
    monkeypatch.setattr(lib, "http_get_json", fake)


class TestCheckAlert:
    def test_inactive_when_no_matching_alerts(self, monkeypatch, capsys):
        _stub_http(monkeypatch, {"data": {"alerts": []}})
        assert emit_result(ca.check_alert("HighCPU", "db-a", "http://localhost:9090")) == 0
        out = capsys.readouterr().out
        payload = json.loads(out)
        assert payload["state"] == "inactive"
        assert payload["alert"] == "HighCPU"
        assert payload["tenant"] == "db-a"

    def test_inactive_when_alertname_does_not_match(self, monkeypatch, capsys):
        _stub_http(monkeypatch, {"data": {"alerts": [
            {"labels": {"alertname": "OtherAlert", "tenant": "db-a"}, "state": "firing"},
        ]}})
        assert emit_result(ca.check_alert("HighCPU", "db-a", "http://localhost:9090")) == 0
        out = capsys.readouterr().out
        assert json.loads(out)["state"] == "inactive"

    def test_firing_when_tenant_label_matches(self, monkeypatch, capsys):
        _stub_http(monkeypatch, {"data": {"alerts": [
            {"labels": {"alertname": "HighCPU", "tenant": "db-a"},
             "state": "firing", "activeAt": "2026-05-07T10:00:00Z"},
        ]}})
        assert emit_result(ca.check_alert("HighCPU", "db-a", "http://localhost:9090")) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["state"] == "firing"
        assert payload["details"][0]["state"] == "firing"

    def test_firing_via_instance_label_fallback(self, monkeypatch, capsys):
        # tenant label absent but instance matches.
        _stub_http(monkeypatch, {"data": {"alerts": [
            {"labels": {"alertname": "HighCPU", "instance": "db-a"},
             "state": "firing", "activeAt": "2026-05-07T10:00:00Z"},
        ]}})
        assert emit_result(ca.check_alert("HighCPU", "db-a", "http://localhost:9090")) == 0
        assert json.loads(capsys.readouterr().out)["state"] == "firing"

    def test_pending_when_only_pending_matches(self, monkeypatch, capsys):
        _stub_http(monkeypatch, {"data": {"alerts": [
            {"labels": {"alertname": "HighCPU", "tenant": "db-a"}, "state": "pending"},
        ]}})
        assert emit_result(ca.check_alert("HighCPU", "db-a", "http://localhost:9090")) == 0
        assert json.loads(capsys.readouterr().out)["state"] == "pending"

    def test_firing_takes_priority_over_pending(self, monkeypatch, capsys):
        # firing > pending — even if pending appears first.
        _stub_http(monkeypatch, {"data": {"alerts": [
            {"labels": {"alertname": "HighCPU", "tenant": "db-a"}, "state": "pending"},
            {"labels": {"alertname": "HighCPU", "tenant": "db-a"}, "state": "firing"},
        ]}})
        assert emit_result(ca.check_alert("HighCPU", "db-a", "http://localhost:9090")) == 0
        assert json.loads(capsys.readouterr().out)["state"] == "firing"

    def test_unknown_when_no_firing_or_pending(self, monkeypatch, capsys):
        # Match exists but state is neither firing nor pending — falls
        # through the elif/else ladder to "unknown".
        _stub_http(monkeypatch, {"data": {"alerts": [
            {"labels": {"alertname": "HighCPU", "tenant": "db-a"}, "state": "resolved"},
        ]}})
        assert emit_result(ca.check_alert("HighCPU", "db-a", "http://localhost:9090")) == 0
        assert json.loads(capsys.readouterr().out)["state"] == "unknown"

    def test_http_error_exits_caller_error(self, monkeypatch, capsys):
        _stub_http(monkeypatch, None, err="connection refused")
        # #3617: no document — a CallerError, which run() ends at rc 2 with
        # the cause on stderr (it was an {"error": …} document on stdout).
        rc = _caller_error_exit(
            lambda: ca.check_alert("HighCPU", "db-a", "http://localhost:9090"))
        assert rc == 2  # EXIT_CALLER_ERROR (#452: cannot reach Prometheus)
        out = capsys.readouterr()
        assert out.out == ""
        assert "cannot read Prometheus alerts (http://localhost:9090)" in out.err
        assert "connection refused" in out.err


@pytest.mark.parametrize("payload,defect", [
    ({"status": "success"}, "'data' is missing or not an object"),
    ({"status": "success", "data": {}}, "'data.alerts' is missing or not a list"),
    ({"status": "error", "error": "bad_data"}, "bad_data"),
    ({"status": "success", "data": {"alerts": [{"labels": {"alertname": 1}}]}},
     "alert[0].labels.alertname is not a string"),
], ids=["no-data", "no-alerts", "error-status", "label-not-string"])
def test_an_answer_that_is_not_one_is_rc2_not_inactive(monkeypatch, capsys, payload, defect):
    """#3133: these used to read as no alert — "inactive", rc 0. #3617: rc 2
    with stdout empty, the defect named on stderr."""
    _stub_http(monkeypatch, payload)
    assert _caller_error_exit(
        lambda: ca.check_alert("HighCPU", "db-a", "http://localhost:9090")) == 2
    out = capsys.readouterr()
    assert out.out == ""
    assert defect in out.err, out.err


# ── 重構 W2：tenant 比對是整個 label 值相等，不是子字串 ─────────────────
@pytest.mark.parametrize("labels", [
    {"alertname": "HighCPU", "tenant": "tenant-10"},       # 前綴相同的另一個租戶
    {"alertname": "HighCPU", "instance": "tenant-1:9104"},  # instance 只是含它
    {"alertname": "HighCPU", "job": "tenant-1-exporter"},   # 別的 label 含它
], ids=["sibling-tenant", "instance-contains", "other-label-contains"])
def test_a_label_that_merely_contains_the_tenant_does_not_match(monkeypatch, capsys, labels):
    """以前多一個 ``tenant in str(labels)``：``tenant-1`` 會吃到 ``tenant-10``
    的告警，回報 firing。"""
    _stub_http(monkeypatch, {"data": {"alerts": [{"labels": labels, "state": "firing"}]}})
    assert emit_result(ca.check_alert("HighCPU", "tenant-1", "http://localhost:9090")) == 0
    assert json.loads(capsys.readouterr().out)["state"] == "inactive"
