"""The gateway's per-tenant rate limiter never evicts a tenant (#4593).

WHY: Envoy's local_ratelimit keeps one token bucket per distinct descriptor
value in an LRU capped by `max_dynamic_descriptors`, with no expiry, and a value
that was evicted comes back to a NEW, FULL bucket (envoy 1.38.0
source/extensions/filters/common/local_ratelimit/local_ratelimit_impl.cc,
DynamicDescriptor::addOrGetDescriptor). With the cap below the number of
tenants active within a bucket's refill time (20 s at the defaults), tenants
are evicted before their bucket would have refilled, and the per-tenant limit
loosens without any stat to show it. The old default, 1024, was below the
platform's measured scale.

The per-tenant key is the verified JWT's tenant_id, and tenant-api issues
tokens only for tenants the exporter serves (#4601), so the key space is the
tenant set: the cap is uint32 max and there is no value to size. A per-tenant
size key in values would be a second copy of the platform's scale that drifts;
it is removed and refused when set (`--reuse-values` carries old values).

WHAT IS CHECKED:
* the rendered per_tenant filter's max_dynamic_descriptors is uint32 max;
* values.yaml has no rateLimit.perTenant.maxDynamicDescriptors;
* setting it fails the render, naming the issue.
per_token keeps a memory-budget cap (its keys grow with minted tokens); that
value is a tuning knob, not checked here.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "tests"))

from _helm_gate import HAS_HELM, helm_required  # noqa: E402

_CHART = _REPO / "helm/federation-gateway"
_UINT32_MAX = 2**32 - 1


def _render(*sets: str) -> subprocess.CompletedProcess:
    args = ["helm", "template", "t", str(_CHART), "-n", "x"]
    for s in sets:
        args += ["--set", s]
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", timeout=120)


def _rate_limit_filters(rendered: str) -> dict:
    cm = next(d for d in yaml.safe_load_all(rendered)
              if d and d["kind"] == "ConfigMap" and "envoy.yaml" in (d.get("data") or {}))
    envoy = yaml.safe_load(cm["data"]["envoy.yaml"])
    found = {}

    def walk(node):
        if isinstance(node, dict):
            name = node.get("name")
            if isinstance(name, str) and name.startswith("envoy.filters.http.local_ratelimit."):
                found[name.rsplit(".", 1)[1]] = node["typed_config"]
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    walk(envoy)
    return found


@pytest.mark.skipif(not HAS_HELM and helm_required() is None, reason="helm CLI not on PATH")
def test_per_tenant_table_never_evicts() -> None:
    assert HAS_HELM, f"helm is required here: {helm_required()}"
    out = _render()
    assert out.returncode == 0, out.stderr
    filters = _rate_limit_filters(out.stdout)
    assert set(filters) == {"per_ip", "per_token", "per_tenant"}, sorted(filters)
    assert filters["per_tenant"]["max_dynamic_descriptors"] == _UINT32_MAX, filters["per_tenant"]


def test_values_have_no_per_tenant_size_key() -> None:
    v = yaml.safe_load((_CHART / "values.yaml").read_text(encoding="utf-8"))
    assert "maxDynamicDescriptors" not in v["rateLimit"]["perTenant"], v["rateLimit"]["perTenant"]


@pytest.mark.skipif(not HAS_HELM and helm_required() is None, reason="helm CLI not on PATH")
def test_a_carried_per_tenant_size_key_fails_the_render() -> None:
    assert HAS_HELM, f"helm is required here: {helm_required()}"
    out = _render("rateLimit.perTenant.maxDynamicDescriptors=1024")
    assert out.returncode != 0, "render accepted the removed rateLimit.perTenant.maxDynamicDescriptors"
    assert "#4593" in out.stderr and "maxDynamicDescriptors" in out.stderr, out.stderr
