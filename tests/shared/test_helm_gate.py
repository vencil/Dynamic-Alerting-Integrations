"""`tests/_helm_gate.py`: where a missing `helm` is a failure (#1300, #2955, #4966).

`test_helm_present_when_required` is the one fail-closed guard against silent
disarmament. Every rendered-manifest assertion in the suite (values.schema.json
rejection, the NetworkPolicy consumer sets, the egress allowlists, the VRL
renders) skips without helm, so a broken `azure/setup-helm` step in CI, or a
remote session whose start hook never installed helm, would otherwise pass
green with all of them disarmed. CLAUDE.md names this test: in a remote session
without helm it is RED, and the fix is the session-start hook, not the test.

The rest pins the gate itself on a stand-in environment, since this run's
environment exercises only one of its branches.
"""
from __future__ import annotations

import pytest

import _helm
import _helm_gate
from _helm_gate import HAS_HELM, helm_required, skip_or_fail_without_helm


def test_helm_present_when_required() -> None:
    reason = helm_required()
    if reason:
        assert HAS_HELM, (
            f"{reason}: but `helm` is not on PATH — in CI the 'Set up Helm' step is "
            "missing or broke; in a remote session the session-start hook did not "
            "install it. Every helm-gated render assertion would have skipped.")


@pytest.mark.parametrize("env, required", [
    ({}, False),
    ({"VIBE_REQUIRE_HELM": "1"}, True),
    ({"VIBE_REQUIRE_HELM": "0"}, False),
    ({"CLAUDE_CODE_REMOTE": "true"}, True),
    ({"CLAUDE_CODE_REMOTE": "false"}, False),
])
def test_where_helm_is_required(monkeypatch, env, required) -> None:
    monkeypatch.delenv("VIBE_REQUIRE_HELM", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_REMOTE", raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert (helm_required() is not None) is required


def test_without_helm_it_skips_or_fails(monkeypatch) -> None:
    monkeypatch.setattr(_helm_gate, "HAS_HELM", False)
    monkeypatch.delenv("VIBE_REQUIRE_HELM", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_REMOTE", raising=False)
    with pytest.raises(pytest.skip.Exception):
        skip_or_fail_without_helm()
    monkeypatch.setenv("VIBE_REQUIRE_HELM", "1")
    with pytest.raises(pytest.fail.Exception, match="not on PATH"):
        skip_or_fail_without_helm()
    # `_helm.render` asks the same gate before it runs anything.
    with pytest.raises(pytest.fail.Exception, match="not on PATH"):
        _helm.render("helm/does-not-matter")


def test_argv_is_helm_template_release_chart_then_the_callers_args() -> None:
    assert tuple(_helm.argv("c", "-f", "v.yaml")) == ("helm", "template", "t", "c", "-f", "v.yaml")
    assert tuple(_helm.argv("c", release="r")) == ("helm", "template", "r", "c")
