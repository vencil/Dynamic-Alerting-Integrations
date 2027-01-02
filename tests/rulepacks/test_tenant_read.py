"""How a rule pack reads a tenant exporter's series (_lib_tenant_read.py): what
the writer turns an author's selector into, and what it leaves alone."""
from __future__ import annotations

from pathlib import Path

import pytest

import _lib_consumer_read
import _lib_tenant_read as lib

REPO = Path(__file__).resolve().parents[2]

JOIN = "* on(namespace) group_left(tenant) tenant:exporter_namespace:info"


def expand(expr: str) -> str:
    return lib.expand(expr, _lib_consumer_read.promql_shape([expr])[0])


READS = {
    "mysql_up == 0":
        f'(mysql_up{{job="tenant-exporters", tenant!=""}} or on(namespace, da_cluster) mysql_up{{tenant=""}} {JOIN}) == 0',
    # An aggregation's own parentheses are the read's.
    'sum by(tenant) (rate(redis_x{cmd=~"a|b"}[5m] offset 1m))':
        'sum by(tenant) (rate(redis_x{cmd=~"a|b", job="tenant-exporters", tenant!=""}[5m] offset 1m)'
        f' or on(namespace, da_cluster) rate(redis_x{{cmd=~"a|b", tenant=""}}[5m] offset 1m) {JOIN})',
    # The job the author wrote is the read's first half already.
    '(pg_up{job="tenant-exporters"})':
        f'(pg_up{{job="tenant-exporters", tenant!=""}} or on(namespace, da_cluster) pg_up{{tenant=""}} {JOIN})',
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
    'redis_up{job="redis"}', 'redis_up{tenant=~"a.*"}', '{__name__="redis_up"}'])
def test_a_matcher_the_read_cannot_keep_is_refused(expr):
    with pytest.raises(lib.ReadError):
        expand(expr)
