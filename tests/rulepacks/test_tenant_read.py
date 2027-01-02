"""How a rule pack reads a tenant exporter's series (_lib_tenant_read.py): what
the writer turns an author's selector into, and what it leaves alone."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

import _lib_tenant_read as tenant_read
import baseline_discovery
import byo_check
import generate_rulepack_derived as derived
from _lib_consumer_read import RULE_PACKS

REPO = Path(__file__).resolve().parents[2]
_REQUIRE_ENV = "PRESENCE_PROMTOOL_REQUIRE"

JOIN = "* on(namespace) group_left(tenant) tenant:exporter_namespace:info"


def expand(expr: str) -> str:
    return derived.expand_reads(expr)


READS = {
    "mysql_up == 0":
        f'(mysql_up{{job="tenant-exporters", tenant!=""}} or on(namespace, da_cluster, instance) mysql_up{{tenant=""}} {JOIN}) == 0',
    # An aggregation's own parentheses are the read's.
    'sum by(tenant) (rate(redis_x{cmd=~"a|b"}[5m] offset 1m))':
        'sum by(tenant) (rate(redis_x{cmd=~"a|b", job="tenant-exporters", tenant!=""}[5m] offset 1m)'
        f' or on(namespace, da_cluster, instance) rate(redis_x{{cmd=~"a|b", tenant=""}}[5m] offset 1m) {JOIN})',
    # The job the author wrote is the read's first half already.
    '(pg_up{job="tenant-exporters"})':
        f'(pg_up{{job="tenant-exporters", tenant!=""}} or on(namespace, da_cluster, instance) pg_up{{tenant=""}} {JOIN})',
}


@pytest.mark.parametrize("expr", READS)
def test_a_selector_becomes_the_read(expr):
    assert expand(expr) == READS[expr]


@pytest.mark.parametrize("expr", READS.values())
def test_writing_it_again_changes_nothing(expr):
    assert expand(expr) == expr


@pytest.mark.parametrize("expr", [
    'user_state_filter{filter="maintenance"} == 1',            # threshold-exporter's
    "tenant:redis_connected_clients:max > 1",                  # a recorded name
    'kube_pod_info * on(namespace) group_left(tenant) tenant:namespace_declared:info',
    'probe_success{job="tenant-exporters"} == 0',              # its namespace is the prober's
    'group by(namespace, job) (redis_up{tenant=""})',          # asks for the unnamed ones
    'up{job="tenant-exporters"} == 0',                         # `up` has a record of its own
])
def test_what_is_not_an_exporter_read_stays(expr):
    assert expand(expr) == expr


@pytest.mark.parametrize("expr", [
    'redis_up{job="redis"}', 'redis_up{tenant=~"a.*"}', '{__name__="redis_up"}',
    # A range function's read is written around the whole call.
    'predict_linear(redis_x[5m], scalar(mysql_up))'])
def test_a_read_it_cannot_write_is_refused(expr):
    with pytest.raises(derived.ShapeError):
        expand(expr)


def _promtool(tmp_path, series: "dict[str, str]", asks: "list[tuple[str, str, list[tuple[str, float]]]]"):
    """Evaluate each (expr, at, the samples expected) over *series*."""
    exe = shutil.which("promtool")
    if exe is None:
        if os.environ.get(_REQUIRE_ENV) == "1":
            pytest.fail(f"{_REQUIRE_ENV}=1 but promtool is not on PATH")
        pytest.skip(f"promtool is not on PATH ({_REQUIRE_ENV}=1 makes this a failure)")
    doc = {"evaluation_interval": "1m", "tests": [{
        "interval": "1m",
        "input_series": [{"series": k, "values": v} for k, v in series.items()],
        "promql_expr_test": [
            {"expr": expr, "eval_time": at, "exp_samples": [{"labels": ls, "value": v} for ls, v in want]}
            for expr, at, want in asks]}]}
    path = tmp_path / "query_test.yaml"
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    run = subprocess.run([exe, "test", "rules", str(path)], capture_output=True,
                         text=True, encoding="utf-8", timeout=120, check=False)
    assert run.returncode == 0, run.stdout[-3000:] + run.stderr[-2000:]


def test_a_tool_asks_for_what_the_rules_judge(tmp_path):
    """Namespace n is t-b's and the platform's job reads its target x as t-a's:
    the other job's copy of x is left out of the rules for t-b, so a tool asking
    for t-b alone leaves it out too. Target y is scraped by t-b's job only."""
    threads = "mysql_global_status_threads_connected"
    of_b = baseline_discovery.in_namespaces(
        baseline_discovery._exporter_read(threads).format(tenant="t-b"), "t-b", ["n"])
    named = [('{tenant="t-b", job="mine", namespace="n", instance="y"}', 3)]
    _promtool(tmp_path, {
        'tenant:exporter_namespace:info{tenant="t-b", namespace="n"}': "1x10",
        threads + '{job="tenant-exporters", tenant="t-a", namespace="n", instance="x"}': "1x10",
        threads + '{job="mine", namespace="n", instance="x"}': "2x10",
        threads + '{job="mine", namespace="n", instance="y"}': "3x10",
    }, [
        (f'{tenant_read.read(threads)} and on(tenant) label_replace(vector(1), "tenant", "t-b", "", "")', "5m", named),
        (tenant_read.read_of_tenant(threads, "t-b"), "5m", named),
        (of_b, "5m", [(threads + '{job="mine", namespace="n", instance="y"}', 3)]),
    ])


def test_a_target_the_pack_found_a_tenant_for_is_counted_with_it(tmp_path):
    """byo-check warns of the targets with no tenant: not of one whose
    namespace names it, which the scrape's own row does not say."""
    _promtool(tmp_path, {
        'up{job="tenant-exporters", namespace="n", instance="a"}': "1x10",
        'up{job="tenant-exporters", namespace="nobody", instance="b"}': "1x10",
        'tenant_instance:exporter_up:current{tenant="t-b", job="tenant-exporters", namespace="n", instance="a"}': "1x10",
    }, [(byo_check.TENANT_EXPORTER_TARGETS_QUERY, "5m", [("{}", 1), ('{tenant="t-b"}', 1)])])


def test_after_a_restart_the_last_owner_of_a_namespace_is_back(tmp_path):
    """threshold-exporter is down and Prometheus was too: of the hour's rows
    the latest counts, not an earlier owner's. Two namespaces, so that neither
    the order of the names nor of the series decides it."""
    pack = yaml.safe_load((REPO / RULE_PACKS.directory / RULE_PACKS.file_name("liveness")).read_text(encoding="utf-8"))
    record = tenant_read.NAMESPACE_RECORD
    expr = next(r["expr"] for g in pack["groups"] for r in g["rules"] if r.get("record") == record)
    _promtool(tmp_path, {
        record + '{tenant="t-a", namespace="one"}': "1x10 stale",
        record + '{tenant="t-b", namespace="one"}': "_x10 1x10 stale",
        record + '{tenant="t-b", namespace="two"}': "1x10 stale",
        record + '{tenant="t-a", namespace="two"}': "_x10 1x10 stale",
    }, [(expr, "41m", [('{tenant="t-b", namespace="one"}', 1), ('{tenant="t-a", namespace="two"}', 1)])])
