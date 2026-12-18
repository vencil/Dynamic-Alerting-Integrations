"""test_federation_revoked_on_missing.py — revokedSet.onMissing wiring (#996).

What the gateway does when revoked.txt is ABSENT is chosen by
`revokedSet.onMissing` (keep | deny | allow, default keep) and templated into
files/revoked_check.lua as a string literal. The runtime behaviour of `keep`
is exercised against real Envoy in tests/federation-e2e (S12); this file
guards what the chart has to get right for that value to mean what
values.yaml says:

  * the filter takes the mode from the chart, through the one validating
    helper, never a hard-coded literal;
  * the default is `keep` — the whole point of #996 is that a deleted or
    unmounted key no longer clears the enforcement plane;
  * a value outside the enum FAILS the render rather than reaching a Lua
    branch that treats "anything else" as one of the three;
  * a release upgraded with --reuse-values from a chart without the key gets
    `keep`, not a render error;
  * every mode keeps emitting the `revoked-set missing` phrase the
    FederationGatewayRevokedSetMissing alert counts.

Static layer needs no helm; the render layer is gated on the helm CLI (same
split as test_revoked_set_contract_guard.py).
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

_CHART = "helm/federation-gateway"
_LUA = "helm/federation-gateway/files/revoked_check.lua"
_MODES = ("keep", "deny", "allow")

_HAS_HELM = shutil.which("helm") is not None
_needs_helm = pytest.mark.skipif(not _HAS_HELM, reason="helm CLI not on PATH")


@pytest.fixture(scope="session")
def repo_root() -> Path:
    return Path(__file__).parent.parent.parent


# ── static layer (no helm) ───────────────────────────────────────────────────
def test_the_lua_takes_the_mode_from_the_validating_helper(repo_root: Path):
    """A literal here would bypass the render-time enum check below."""
    lua = (repo_root / _LUA).read_text(encoding="utf-8")
    assert re.search(
        r'^local ON_MISSING = "\{\{ include "federation-gateway\.revokedOnMissing" \. \}\}"$',
        lua, re.M)


def test_the_default_is_keep(repo_root: Path):
    values = yaml.safe_load((repo_root / _CHART / "values.yaml").read_text(encoding="utf-8"))
    assert values["revokedSet"]["onMissing"] == "keep"


def test_only_allow_clears_the_set(repo_root: Path):
    """The pre-#996 missing branch assigned an empty set unconditionally.
    Exactly one clearing assignment may remain, and it must sit under the
    `allow` guard."""
    lua = (repo_root / _LUA).read_text(encoding="utf-8")
    clears = [m.start() for m in re.finditer(r'^\s+revoked = \{\}\s*$', lua, re.M)]
    assert len(clears) == 1, f"expected exactly one `revoked = {{}}` clear, got {len(clears)}"
    preceding = lua[:clears[0]].rstrip().splitlines()[-1]
    assert preceding.strip() == 'if ON_MISSING == "allow" then', preceding


# ── render layer (helm-gated) ────────────────────────────────────────────────
def _render(repo_root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["helm", "template", "fed", str(repo_root / _CHART),
         "--show-only", "templates/configmap-envoy.yaml", *args],
        capture_output=True, text=True, encoding="utf-8", timeout=60)


def _rendered_lua(proc: subprocess.CompletedProcess) -> str:
    assert proc.returncode == 0, proc.stderr[-600:]
    return yaml.safe_load(proc.stdout)["data"]["revoked_check.lua"]


@_needs_helm
def test_default_renders_keep(repo_root: Path):
    lua = _rendered_lua(_render(repo_root))
    assert 'local ON_MISSING = "keep"' in lua


@_needs_helm
@pytest.mark.parametrize("mode", _MODES)
def test_each_mode_renders_verbatim(repo_root: Path, mode: str):
    lua = _rendered_lua(_render(repo_root, "--set", f"revokedSet.onMissing={mode}"))
    assert f'local ON_MISSING = "{mode}"' in lua
    # The alert's phrase is emitted whatever the mode: keeping the set does
    # not make a vanished file any less the ADR-028 attack shape.
    assert '"federation: revoked-set missing: "' in lua


@_needs_helm
def test_reuse_values_without_the_key_falls_back_to_keep(repo_root: Path):
    """`--set key=null` deletes the key, which is the shape of a release whose
    stored values predate it."""
    lua = _rendered_lua(_render(repo_root, "--set", "revokedSet.onMissing=null"))
    assert 'local ON_MISSING = "keep"' in lua


@_needs_helm
@pytest.mark.parametrize("args", [
    ("--set", "revokedSet.onMissing=dney"),
    ("--set", "revokedSet.onMissing=Keep"),
    ("--set-string", "revokedSet.onMissing="),
    ("--set", "revokedSet.onMissing=true"),
])
def test_a_value_outside_the_enum_aborts_the_render(repo_root: Path, args):
    proc = _render(repo_root, *args)
    assert proc.returncode != 0, f"{args} rendered; the filter would see an unknown mode"
    assert "revokedSet.onMissing must be" in proc.stderr, proc.stderr[-600:]


@_needs_helm
def test_the_guard_is_reachable_without_the_envoy_configmap(repo_root: Path):
    """The validators run from configmap-envoy.yaml; a full render must fail
    the same way, so no template path ships an unchecked value."""
    proc = subprocess.run(
        ["helm", "template", "fed", str(repo_root / _CHART),
         "--set", "revokedSet.onMissing=dney"],
        capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert proc.returncode != 0
    assert "revokedSet.onMissing must be" in proc.stderr
