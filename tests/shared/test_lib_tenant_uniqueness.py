"""`_lib_tenant_uniqueness.verdict_for`: "could not measure" is its own
outcome, never CLEAN. Each way the validator can fail to answer lands in
UNMEASURED with a reason that names it. (#4477: these branches were covered
only through the retired ConfigMap assembler's tests.)"""
from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace

import pytest

import _lib_tenant_uniqueness as tu


@pytest.fixture
def carriers(tmp_path):
    f = tmp_path / "t-a.yaml"
    f.write_text("tenants:\n  t-a: {}\n", encoding="utf-8")
    return {"t-a.yaml": f}


def _answer(monkeypatch, *, stdout="", rc=0, stderr="", raises=None):
    def fake_run(*args, **kwargs):
        if raises is not None:
            raise raises
        return SimpleNamespace(stdout=stdout, returncode=rc, stderr=stderr)
    monkeypatch.setattr(tu.subprocess, "run", fake_run)


def test_a_validator_that_hangs_is_unmeasured(monkeypatch, carriers):
    _answer(monkeypatch, raises=subprocess.TimeoutExpired(cmd="validate", timeout=1))
    v = tu.verdict_for(carriers)
    assert v.outcome == tu.UNMEASURED and "did not finish" in v.reason, v


def test_a_validator_that_prints_nothing_is_unmeasured(monkeypatch, carriers):
    _answer(monkeypatch, stdout="  \n", rc=2, stderr="boom")
    v = tu.verdict_for(carriers)
    assert v.outcome == tu.UNMEASURED and "no stdout" in v.reason and "boom" in v.reason, v


def test_output_that_does_not_parse_is_unmeasured(monkeypatch, carriers):
    _answer(monkeypatch, stdout="{not json")
    v = tu.verdict_for(carriers)
    assert v.outcome == tu.UNMEASURED and "not parseable" in v.reason, v


def test_output_that_is_not_a_list_is_unmeasured(monkeypatch, carriers):
    _answer(monkeypatch, stdout=json.dumps({"check": tu.CHECK_NAME}))
    v = tu.verdict_for(carriers)
    assert v.outcome == tu.UNMEASURED and "expected a list" in v.reason, v


def test_a_report_without_the_check_is_unmeasured_and_hands_on_why(monkeypatch, carriers):
    rows = [{"check": "config_dir", "caller_error": True, "details": ["no usable da-guard"]}]
    _answer(monkeypatch, stdout=json.dumps(rows))
    v = tu.verdict_for(carriers)
    assert v.outcome == tu.UNMEASURED and tu.CHECK_NAME in v.reason, v
    assert v.details == ["no usable da-guard"], v
