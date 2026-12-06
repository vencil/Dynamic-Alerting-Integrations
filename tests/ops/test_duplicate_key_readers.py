"""#4064: every reader of a file a declared input also reads refuses a key
(YAML) or a name (JSON) given twice, as the declared input does.

`_lib_input.decode_bytes` refuses it for every declared YAML / JSON input
(`tests/shared/test_caller_paths.py::test_a_declared_document_refuses_content_it_cannot_read`
runs that for each declaration). The same kinds of file had a second reading
that kept the last value in silence — one file, two answers:

* a dashboard: `grafana-import --dashboard` refused it, `--dashboard-dir` and
  the ConfigMap check (`verify_dashboards`) read it with `json.loads`;
* a state file of `state-reconcile --state-dir` (selected `*.json`, as
  `--dashboard-dir`), read with `json.load`.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_TOOLS = Path(__file__).resolve().parents[2] / "scripts" / "tools"
for _p in (_TOOLS, _TOOLS / "ops", _TOOLS / "lint"):
    sys.path.insert(0, str(_p))

import _lib_io  # noqa: E402
import grafana_import  # noqa: E402

DUP_DASHBOARD = b'{"title": "a", "title": "b", "panels": []}'


def test_a_dashboard_file_of_a_directory_with_a_name_twice_is_refused(tmp_path):
    path = tmp_path / "d.json"
    path.write_bytes(DUP_DASHBOARD)
    [result] = grafana_import.import_dashboard(str(path), "cm", "monitoring", dry_run=True,
                                               raw=DUP_DASHBOARD)
    assert (result["status"], result["caller_error"]) == ("fail", True), result
    assert result["detail"] == ("Invalid JSON in d.json: not valid JSON: "
                                "the name 'title' is given twice in one object"), result


@pytest.mark.parametrize("raw, got", [(b"[]", "a list"), (b"1", "a number")])
def test_a_dashboard_file_of_a_directory_that_is_no_object_is_refused(tmp_path, raw, got):
    """The top level of the wrong type, in the words --dashboard uses
    (`_lib_input.refuse_top`) — not Python's AttributeError text."""
    path = tmp_path / "d.json"
    path.write_bytes(raw)
    [result] = grafana_import.import_dashboard(str(path), "cm", "monitoring", dry_run=True,
                                               raw=raw)
    assert (result["status"], result["caller_error"]) == ("fail", True), result
    assert result["detail"] == f"Invalid JSON in d.json: the top level is not a mapping (got {got})"


@pytest.mark.parametrize("value", ["[]", 5])
def test_a_configmap_dashboard_that_is_no_object_fails_the_check(monkeypatch, value):
    item = {"metadata": {"name": "cm"}, "data": {"d.json": value}}
    monkeypatch.setattr(grafana_import, "kubectl_list", lambda *a, **k: [item])
    checks = grafana_import.verify_dashboards("monitoring")
    assert [(c["check"], c["status"]) for c in checks] == [("cm/cm/d.json", "fail")], checks


def test_a_dashboard_in_a_configmap_with_a_name_twice_fails_the_check(monkeypatch):
    item = {"metadata": {"name": "cm"}, "data": {"d.json": DUP_DASHBOARD.decode()}}
    monkeypatch.setattr(grafana_import, "kubectl_list", lambda *a, **k: [item])
    checks = grafana_import.verify_dashboards("monitoring")
    assert [(c["check"], c["status"]) for c in checks] == [("cm/cm/d.json", "fail")], checks


def test_a_state_file_with_a_name_twice_is_refused(tmp_path):
    """`state-reconcile --state-dir` selects `*.json` as `--dashboard-dir`
    does; its files are decoded as every caller file is (#4064 review)."""
    import state_reconcile
    path = tmp_path / "c1.json"
    path.write_text('{"schema_version": "0.1", "schema_version": "1.0"}', encoding="utf-8")
    data, err = state_reconcile.read_state(path)
    assert data is None
    assert err == "not valid JSON: the name 'schema_version' is given twice in one object"
