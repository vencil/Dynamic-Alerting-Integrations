"""docs/integration/ebpf-request-metrics.md: its scrape job decides whose
metrics are whose. The end-to-end test (tests/obi-e2e) runs it against a real
OBI once a week; this one holds the same block on every PR.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

import _lib_toolchain
import _registry_lib
from _lib_validation import re2_fullmatch
from _lib_yaml_strict import strict_safe_load

ROOT = Path(__file__).resolve().parents[2]
GUIDES = [ROOT / "docs" / "integration" / f"ebpf-request-metrics{ext}" for ext in (".md", ".en.md")]


def _blocks(path: Path) -> list:
    return [strict_safe_load(b)
            for b in re.findall(r"```yaml\n(.*?)```", path.read_text(encoding="utf-8"), re.S)]


def _with_key(key: str) -> dict:
    (block,) = [b for b in _blocks(GUIDES[0]) if key in b]
    return block


def _scrape() -> dict:
    (job,) = _with_key("scrape_configs")["scrape_configs"]
    return job


def _relabel(series: "dict[str, str]") -> "dict[str, str] | None":
    """*series* through the guide's metric_relabel_configs; None when dropped.
    Only the actions the block uses: another one fails here, by name."""
    labels = dict(series)
    for step in _scrape()["metric_relabel_configs"]:
        action, regex = step.get("action", "replace"), step["regex"]
        value = ";".join(labels.get(name, "") for name in step.get("source_labels", []))
        if action == "keep":
            if not re2_fullmatch(regex, value):
                return None
        elif action == "labeldrop":
            labels = {k: v for k, v in labels.items() if not re2_fullmatch(regex, k)}
        elif action == "replace":
            match = re.fullmatch(regex, value)
            if match:
                labels[step["target_label"]] = match.expand(
                    step.get("replacement", "$1").replace("$1", r"\1"))
        else:
            pytest.fail(f"relabel action {action!r} is not modelled")
    return labels


METRIC = "http_server_request_duration_seconds_count"


@pytest.mark.parametrize("instance,extra,namespace", [
    ("team-a.api-1.app", {}, "team-a"),
    ("team-a.api.v2-1.app", {}, "team-a"),  # a pod name may hold dots
    # what a tenant can write on its own pod
    ("team-evil.api-1.app", {"k8s_namespace_name": "team-a"}, "team-evil"),
    ("team-evil.api-1.app", {"namespace": "team-a", "tenant": "alpha"}, "team-evil"),
    # OBI before it knows the pod: <host name>:<pid>
    ("team-a.example.com:4242", {}, None),
    ("team-a:4242", {"namespace": "team-a"}, None),
    ("", {"k8s_namespace_name": "team-a"}, None),
])
def test_the_namespace_comes_from_the_pod_obi_saw(instance, extra, namespace):
    got = _relabel({"__name__": METRIC, "exported_instance": instance, **extra})
    if namespace is None:
        assert got is None
    else:
        assert got["namespace"] == namespace
        assert "tenant" not in got
        assert got["__name__"] == "obi_" + METRIC


@pytest.mark.parametrize("metric", ["bpf_probe_latency_seconds", "obi_build_info", "target_info",
                                    "traces_spanmetrics_calls_total"])
def test_other_series_are_dropped(metric):
    assert _relabel({"__name__": metric, "exported_instance": "team-a.api-1.app"}) is None


def test_obis_instance_label_reaches_the_relabelling():
    """Without `instance` in a select list, or with honor_labels, there is no
    exported_instance and every series of that metric is dropped."""
    assert _scrape()["honor_labels"] is False
    select = _with_key("discovery")["attributes"]["select"]
    assert select and all("instance" in s["include"] for s in select.values()), select


def test_the_prefix_is_the_registrys():
    prefix = _scrape()["metric_relabel_configs"][-1]["replacement"].removesuffix("$1")
    assert (prefix,) == _registry_lib.optional_source_prefixes(_registry_lib.load_registry())


def test_both_languages_carry_the_same_configuration():
    assert _blocks(GUIDES[0]) == _blocks(GUIDES[1])


@pytest.mark.parametrize("guide", GUIDES, ids=["zh", "en"])
def test_the_guide_names_the_obi_version_that_is_tested(guide):
    """Red on an OBI upgrade on purpose: read the release's known problems
    (TELEMETRY.md), then change the guide. The overhead block names the version
    it was measured with."""
    text = re.sub(r"<!-- OBI_OVERHEAD_START -->.*?<!-- OBI_OVERHEAD_END -->", "",
                  guide.read_text(encoding="utf-8"), flags=re.S)
    named = re.findall(r"\bv\d+\.\d+\.\d+\b", text)
    assert len(named) >= 2 and set(named) == {_lib_toolchain.get("obi", "OBI_VERSION")}


def test_a_ratio_divides_by_all_requests():
    """A recipe's selectors apply to both sides of a ratio: the same metric on
    both sides is always 1. The errors come from the guide's recording rule."""
    recorded = {r["record"]: r["expr"] for g in _with_key("groups")["groups"]
                for r in g["rules"] if "record" in r}
    ratios = [a for t in _with_key("tenants")["tenants"].values()
              for a in t["_custom_alerts"] if a["recipe"] == "ratio"]
    assert ratios
    for alert in ratios:
        assert "selectors" not in alert and "selectors_re" not in alert, alert
        assert recorded[alert["metric"]].startswith(alert["denominator_metric"] + "{"), alert


def test_no_example_alerts_on_database_metrics():
    """OBI misses statements prepared before it started: tests/obi-e2e, database."""
    alerts = [a for t in _with_key("tenants")["tenants"].values() for a in t["_custom_alerts"]]
    assert {a["recipe"] for a in alerts} == {"ratio", "p99_latency"}
    assert all(a["metric"].startswith("obi_http_") for a in alerts), alerts


def _series(up: "dict[str, str]", measured: "dict[str, str]", desired: int = 2) -> list:
    return ([{"series": f'up{{job="obi",node="{n}"}}', "values": v} for n, v in up.items()]
            + [{"series": f'obi_{METRIC}{{namespace="obi",node="{n}"}}', "values": v} for n, v in measured.items()]
            # A tenant's series of a node never stands in for OBI's own.
            + [{"series": f'obi_{METRIC}{{namespace="team-a",node="{n}"}}', "values": "1x40"} for n in ("a", "b")]
            + [{"series": 'kube_daemonset_status_desired_number_scheduled{namespace="obi",daemonset="obi"}',
                "values": f"{desired}x40"}])


@pytest.mark.parametrize("series,fires_for", [
    (_series({"a": "1x40", "b": "1x40"}, {"a": "1x40", "b": "1x40"}), []),
    (_series({"a": "1x40", "b": "1x40"}, {"a": "1x40"}), [{"node": "b"}]),                     # up, blind
    (_series({"a": "1x40", "b": "1x2 0x40"}, {"a": "1x40", "b": "1x2 stale"}), [{"node": "b"}]),  # keeps crashing
    (_series({"a": "1x40", "b": "1x40"}, {"a": "1x40", "b": "1x4 stale _ 1x40"}), []),         # a restart
    (_series({}, {}), [{"job": "obi"}]),                                                       # no OBI
    (_series({"a": "1x40"}, {"a": "1x40"}), [{}]),                                             # no pod on node b
    (_series({"a": "1x40"}, {"a": "1x40"}, desired=1), []),
    (_series({"a": "1x40"}, {"a": "1x40"})                                                     # two on a, none on b
     + [{"series": 'up{job="obi",node="a",instance="second"}', "values": "1x40"}], [{}]),
], ids=["healthy", "blind", "crash-loop", "restart", "gone", "unscheduled", "one-node", "doubled"])
def test_obi_not_measuring(tmp_path, series, fires_for):
    exe = shutil.which("promtool")
    if exe is None and os.environ.get("CLAUDE_CODE_REMOTE") == "true":
        pytest.fail("promtool is not on PATH (session-start installs it)")
    if exe is None and os.environ.get("OBI_GUIDE_PROMTOOL_REQUIRE") == "1":
        pytest.fail("OBI_GUIDE_PROMTOOL_REQUIRE=1 but promtool is not on PATH")
    if exe is None:
        pytest.skip("promtool is not on PATH")
    groups = _with_key("groups")
    (alert,) = [r for g in groups["groups"] for r in g["rules"] if r.get("alert") == "ObiNotMeasuring"]
    alert.pop("annotations")  # the end-to-end test renders them
    (tmp_path / "rules.yml").write_text(yaml.safe_dump(groups), encoding="utf-8")
    (tmp_path / "test.yml").write_text(yaml.safe_dump({
        "rule_files": ["rules.yml"], "evaluation_interval": "30s",
        "tests": [{"interval": "30s", "input_series": series, "alert_rule_test": [{
            "eval_time": "8m", "alertname": "ObiNotMeasuring",
            "exp_alerts": [{"exp_labels": {**alert["labels"], **labels}} for labels in fires_for]}]}]}), encoding="utf-8")
    got = subprocess.run([exe, "test", "rules", str(tmp_path / "test.yml")], capture_output=True,
                         encoding="utf-8", timeout=120, check=False)
    assert got.returncode == 0, got.stdout + got.stderr


def test_obi_measures_itself():
    """ObiNotMeasuring reads OBI's own requests: OBI has to select itself, and
    the default exclusion, which names it, has to be replaced."""
    discovery = _with_key("discovery")["discovery"]
    assert {"k8s_namespace": "obi", "exe_path": "*/obi"} in discovery["instrument"]
    assert discovery["default_exclude_instrument"]
    assert not any("obi" in e.get("exe_path", "") for e in discovery["default_exclude_instrument"])
