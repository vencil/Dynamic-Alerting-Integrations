"""vm-cluster mode forwards only paths the gateway wrote itself (#5092).

The behaviour (which path reaches the upstream, which request gets 403) runs
against real Envoy in tests/federation-e2e (S13). These pin, without docker,
the two things it depends on.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml
import _helm

_REPO = Path(__file__).parent.parent.parent
_CHART = _REPO / "helm/federation-gateway"
_MODES = {
    "prom-label-proxy": (),
    "vm-cluster": ("--set", "mode=vm-cluster"),
    "victorialogs": ("--set", "mode=victorialogs", "--set", "jwt.audience=tenant-federation-logs"),
}


def _vm_branch() -> str:
    lua = (_CHART / "files/revoked_check.lua").read_text(encoding="utf-8")
    start = lua.index('if MODE == "vm-cluster" then')
    return lua[start:lua.index('if MODE == "victorialogs" then', start)]


def test_the_path_is_refused_before_it_is_rewritten():
    """The rewrite prepends the account to whatever path is left, so every
    refusal must come first, each ending the request in its own block."""
    branch = _vm_branch()
    marks = [branch.index(m) for m in (
        'path:sub(1, 8) ~= "/api/v1/"',
        'endpoint == "rules" or endpoint == "alerts" or endpoint == "notifiers"',
        'tenant_id:match("^[1-9]%d*$")',
        '":path", "/select/" .. tenant_id .. "/prometheus" .. path')]
    assert marks == sorted(marks)
    for start, end in zip(marks, marks[1:]):
        lines = [ln.strip() for ln in branch[start:end].splitlines()]
        assert "handle:respond(" in lines and "return" in lines, branch[start:end]


@pytest.mark.needs_helm
@pytest.mark.parametrize("mode", sorted(_MODES))
def test_every_mode_canonicalises_the_path_before_its_guard(mode: str):
    proc = _helm.render(_CHART, "--show-only", "templates/configmap-envoy.yaml",
                        *_MODES[mode], release="fed", timeout=60)
    assert proc.returncode == 0, proc.stderr[-600:]
    cfg = yaml.safe_load(yaml.safe_load(proc.stdout)["data"]["envoy.yaml"])
    hcm = cfg["static_resources"]["listeners"][0]["filter_chains"][0]["filters"][0]["typed_config"]
    assert hcm["path_with_escaped_slashes_action"] == "UNESCAPE_AND_FORWARD"
    assert hcm["normalize_path"] is True and hcm["merge_slashes"] is True
