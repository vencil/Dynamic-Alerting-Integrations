"""Every Vector sink that writes to VictoriaLogs is watched by the store-sink alert (#4489).

WHY: VectorStoreSinkDroppingEvents (rule-pack-platform) pages on a batch the
log store refused, by sink name: `component_id=~"..."`. A store sink renamed
or added in helm/vector without the alert's matcher following it is a sink
whose lost batches page nobody — silently, since the alert still has its other
sinks to watch. (The tenant sink was renamed from `vl_tenant_<id>` to
`vl_tenant` in chart 0.16.0; the old matcher `vl_tenant_.+` no longer matches.)
The sink names are read from the chart's render, not written here.

WHAT IS CHECKED:
* the sinks pointed at `victorialogs.host` in a render with logProjection on
  and an operator store sink `victorialogs_<x>` in additionalSinks (the
  naming the values file documents) are the chart's store sinks;
* every `vector_component_discarded_events_total` selector with
  `component_kind="sink"` and a `component_id` matcher, in every alert of the
  rule pack, matches each of them (Prometheus anchors the regex), and none of
  the sinks that do not write to the store (the metrics exporter, a SIEM);
* there is at least one such selector: a rule-pack change that hides it from
  this reading fails here instead of passing with nothing checked.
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

pytestmark = pytest.mark.skipif(not HAS_HELM, reason="helm CLI not on PATH")

_HOST = "vl-store.invalid"
_METRIC = "vector_component_discarded_events_total"
_MATCHER = re.compile(r'(\w+)\s*(=~|!~|!=|=)\s*"((?:[^"\\]|\\.)*)"')


def _rendered_sinks(tmp_path: Path) -> dict:
    extra = tmp_path / "extra.yaml"
    extra.write_text(yaml.safe_dump({"additionalSinks": [
        {"name": "victorialogs_archive", "type": "elasticsearch", "inputs": ["demux", "federation_evidence"],
         "endpoints": [f"http://{_HOST}:9428/insert/elasticsearch/"], "api_version": "v8"},
        {"name": "siem_sink", "type": "http", "inputs": ["demux", "federation_evidence"],
         "uri": "http://siem.invalid/ingest", "encoding": {"codec": "json"}},
    ]}), encoding="utf-8")
    out = subprocess.run(
        ["helm", "template", "t", str(_REPO / "helm/vector"), "-n", "x", "-f", str(extra),
         "--set", f"victorialogs.host={_HOST}",
         "--set", "logProjection.enabled=true",
         "--set", "logProjection.state.namespace=a",
         "--set", "logProjection.confd.namespace=b",
         "--set", "logProjection.generator.image.tag=v9.9.9"],
        check=True, capture_output=True, text=True, encoding="utf-8", timeout=120).stdout
    cm = next(d for d in yaml.safe_load_all(out)
              if d and d["kind"] == "ConfigMap" and "vector-template.yaml" in (d.get("data") or {}))
    return yaml.safe_load(cm["data"]["vector-template.yaml"])["sinks"]


def _writes_to_store(sink: dict) -> bool:
    targets = [*(sink.get("endpoints") or []), sink.get("uri") or ""]
    return any(t.startswith(f"http://{_HOST}:") for t in targets)


def _selectors(expr: str) -> list[str]:
    """The text inside `{...}` after each occurrence of the metric name."""
    found = []
    for m in re.finditer(re.escape(_METRIC) + r"\s*\{", expr):
        end = expr.index("}", m.end())
        found.append(expr[m.end():end])
    return found


def _component_id_matchers() -> list[tuple[str, str, str]]:
    doc = yaml.safe_load((_REPO / "rule-packs/rule-pack-platform.yaml").read_text(encoding="utf-8"))
    groups = doc.get("groups") or doc.get("spec", {}).get("groups") or []
    out = []
    for g in groups:
        for rule in g.get("rules") or []:
            if "alert" not in rule:
                continue
            for sel in _selectors(str(rule["expr"])):
                ms = {(k, op, v) for k, op, v in _MATCHER.findall(sel)}
                if ("component_kind", "=", "sink") not in ms:
                    continue
                out += [(rule["alert"], op, v) for k, op, v in ms if k == "component_id"]
    return out


def _matches(op: str, value: str, name: str) -> bool:
    if op == "=":
        return name == value
    if op == "=~":
        return re.fullmatch(value, name) is not None
    raise AssertionError(f"component_id matcher {op!r} is not read by this test")


def test_every_store_sink_is_watched(tmp_path: Path) -> None:
    sinks = _rendered_sinks(tmp_path)
    store = sorted(n for n, s in sinks.items() if _writes_to_store(s))
    other = sorted(n for n, s in sinks.items() if not _writes_to_store(s))
    # The render is what this test reads; these must be there for it to mean anything.
    assert {"victorialogs", "vl_tenant", "victorialogs_archive"} <= set(store), store
    assert {"prometheus", "siem_sink"} <= set(other), other
    matchers = _component_id_matchers()
    assert matchers, "no sink selector with a component_id matcher found in rule-pack-platform.yaml"
    for alert, op, value in matchers:
        missed = [n for n in store if not _matches(op, value, n)]
        assert not missed, f"{alert}: component_id{op}{value!r} misses store sink(s) {missed}"
        extra = [n for n in other if _matches(op, value, n)]
        assert not extra, f"{alert}: component_id{op}{value!r} takes in non-store sink(s) {extra}"
