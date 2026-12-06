"""The tenant projection's per-tenant cap stays above what the gateway admits per tenant (#4489).

WHY: every row of the tenant projection is one federation-gateway audit row,
one per request. helm/vector's `tenant_fair` throttle caps each tenant at
`tenantProjectionRatePerTenant` rows per `window_secs`, so that a tenant whose
refused requests (429) flood the gateway cannot fill the buffer every tenant
shares. The cap is meant to cut ONLY such a flood: set below what the gateway
admits, it would drop admitted requests from the tenant's own copy, silently.
The two numbers live in two charts with no shared values, so this test reads
both charts' defaults and holds them together.

WHAT IS CHECKED:
* the rendered throttle's window is 60 s and its threshold is the vector
  chart's default;
* threshold >= (perTenant.maxTokens + perTenant.tokensPerFill x 60 /
  fillInterval[s]) x autoscaling.maxReplicas — the gateway's token bucket is
  per Envoy replica, so the most one tenant is admitted in a minute is that
  many replicas' burst plus refill.

The formula is per gateway RELEASE. helm/federation-gateway serves one `mode`
per release (metrics or logs), and both write federation_audit rows, so an
install with both needs the vector value multiplied by the number of releases.
The chart default covers one release; this test checks the defaults only.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "tests"))

from _helm_gate import HAS_HELM  # noqa: E402

_WINDOW_SECS = 60


def _seconds(d: str) -> float:
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(ms|s|m|h)", str(d).strip())
    assert m, f"fillInterval {d!r} is not a single-unit duration this test reads"
    return float(m.group(1)) * {"ms": 0.001, "s": 1, "m": 60, "h": 3600}[m.group(2)]


def _gateway_admitted_per_window() -> float:
    v = yaml.safe_load((_REPO / "helm/federation-gateway/values.yaml").read_text(encoding="utf-8"))
    pt = v["rateLimit"]["perTenant"]
    per_replica = pt["maxTokens"] + pt["tokensPerFill"] * _WINDOW_SECS / _seconds(pt["fillInterval"])
    return per_replica * v["autoscaling"]["maxReplicas"]


def test_default_cap_admits_everything_the_gateway_admits() -> None:
    v = yaml.safe_load((_REPO / "helm/vector/values.yaml").read_text(encoding="utf-8"))
    cap = v["tenantProjectionRatePerTenant"]
    admitted = _gateway_admitted_per_window()
    assert cap >= admitted, (
        f"tenantProjectionRatePerTenant {cap} is below the {admitted:g} requests per {_WINDOW_SECS}s the "
        "gateway admits per tenant (helm/federation-gateway rateLimit.perTenant x autoscaling.maxReplicas): "
        "admitted requests would be dropped from the tenant's own copy. Raise it with the gateway's limits.")


@pytest.mark.skipif(not HAS_HELM, reason="helm CLI not on PATH")
def test_rendered_throttle_uses_the_window_the_formula_assumes() -> None:
    out = subprocess.run(
        ["helm", "template", "t", str(_REPO / "helm/vector"), "-n", "x",
         "--set", "logProjection.enabled=true",
         "--set", "logProjection.state.namespace=a",
         "--set", "logProjection.confd.namespace=b",
         "--set", "logProjection.generator.image.tag=v9.9.9"],
        check=True, capture_output=True, text=True, encoding="utf-8", timeout=120).stdout
    cm = next(d for d in yaml.safe_load_all(out)
              if d and d["kind"] == "ConfigMap" and "vector-template.yaml" in (d.get("data") or {}))
    tf = yaml.safe_load(cm["data"]["vector-template.yaml"])["transforms"]["tenant_fair"]
    assert tf["window_secs"] == _WINDOW_SECS, tf
    v = yaml.safe_load((_REPO / "helm/vector/values.yaml").read_text(encoding="utf-8"))
    assert tf["threshold"] == v["tenantProjectionRatePerTenant"], tf
