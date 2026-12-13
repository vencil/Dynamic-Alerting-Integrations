"""threshold-recommend / threshold-govern read each observed series in
batches of tenants, not once per tenant and key (da-tools refactor W4).

The capacity baseline (`make perf-datools-baseline`) measured 1095 range
queries for 2500 tenants, one per tenant × mapped key. `run_analysis` now
plans the run's queries (a dry run names them) and reads each series
`RANGE_BATCH_TENANTS` tenants at a time, splitting the rows by `tenant`;
each key is still measured on its own tenant's rows by the same client-side
engine. These pin the request count, and that the reports are the ones the
per-tenant reads give (`RANGE_BATCH_TENANTS = 1`: every batch alone, so
every query asked on its own — the path before W4).
"""
from __future__ import annotations

import hashlib
import re

import pytest

import _lib_prometheus  # noqa: E402
import threshold_recommend as tr  # noqa: E402
from factories import make_tenant_yaml, write_yaml  # noqa: E402

pytestmark = pytest.mark.usefixtures("da_guard_env")

_TENANTS = [f"t{i:02d}" for i in range(10)]
#: Mapped in the default observed-map: every tenant writes the first, every
#: other tenant the second.
_MEMORY = "redis_memory_used_bytes"
_CLIENTS = "redis_connected_clients"


def _tree(tmp_path) -> str:
    for i, t in enumerate(_TENANTS):
        keys = {_MEMORY: 1000}
        if i % 2 == 0:
            keys[_CLIENTS] = 50
        write_yaml(str(tmp_path), f"{t}.yaml", make_tenant_yaml(t, keys=keys))
    return str(tmp_path)


def _series_rows(series: str, tenant: str) -> list:
    """One tenant's rows of *series*: varied per tenant, two clusters for
    some, none for one — so the reports differ from tenant to tenant."""
    seed = int(hashlib.sha256(f"{series}/{tenant}".encode()).hexdigest()[:6], 16)
    if seed % 7 == 0:
        return []
    def values(s):
        return [[1_780_000_000 + 600 * i, str(400 + s % 300 + (i * (s % 11 + 2)) % 97)]
                for i in range(1008)]
    labels = {"__name__": series, "tenant": tenant}
    if seed % 3 == 0:
        return [{"metric": {**labels, "da_cluster": c}, "values": values(seed + j)}
                for j, c in enumerate(("a", "b"))]
    return [{"metric": labels, "values": values(seed)}]


class _Prometheus:
    """`threshold_recommend.prometheus_instant`, answering a range selector
    as Prometheus does: `tenant="x"` selects x, `tenant=~"a|b"` each tenant
    the regex matches, every row labelled with its tenant."""

    def __init__(self, monkeypatch, *, batch_fails=False):
        self.queries: list[str] = []

        def instant(prom_url, promql, **_kw):
            self.queries.append(promql)
            series = promql.split("{")[0]
            if m := re.search(r'tenant="([^"]*)"', promql):
                tenants = [m.group(1)]
            else:
                if batch_fails:
                    raise _lib_prometheus.QueryError("refused")
                rx = re.search(r'tenant=~"([^"]*)"', promql).group(1).replace("\\\\", "\\")
                tenants = [t for t in _TENANTS if re.fullmatch(rx, t)]
            rows = [r for t in tenants for r in _series_rows(series, t)]
            return _lib_prometheus._matrix_rows(
                {"status": "success", "data": {"resultType": "matrix", "result": rows}})
        monkeypatch.setattr(tr, "prometheus_instant", instant)


def _run(tree, **kw):
    return tr.run_analysis(tree, prometheus_url="http://prom:9090", **kw)


def test_each_series_is_read_once_per_batch_of_tenants(tmp_path, monkeypatch):
    tree = _tree(tmp_path)
    monkeypatch.setattr(tr, "RANGE_BATCH_TENANTS", 4)
    prom = _Prometheus(monkeypatch)
    batched = _run(tree)
    # memory: 10 tenants → batches of 4, 4, 2; clients: 5 tenants → a batch
    # of 4 and t08 alone, asked as before. Per tenant and key it was 15.
    assert len(prom.queries) == 5
    assert sum('tenant="' in q for q in prom.queries) == 1
    assert sum(k.queried for r in batched for k in r.keys) == 15

    monkeypatch.setattr(tr, "RANGE_BATCH_TENANTS", 1)
    alone = _Prometheus(monkeypatch)
    assert _run(tree) == batched
    assert len(alone.queries) == 15 and all('tenant="' in q for q in alone.queries)


def test_a_batch_that_fails_is_asked_per_tenant(tmp_path, monkeypatch):
    tree = _tree(tmp_path)
    monkeypatch.setattr(tr, "RANGE_BATCH_TENANTS", 4)
    prom = _Prometheus(monkeypatch, batch_fails=True)
    fell_back = _run(tree)
    assert sum('tenant="' in q for q in prom.queries) == 15
    monkeypatch.setattr(tr, "RANGE_BATCH_TENANTS", 1)
    _Prometheus(monkeypatch)
    assert _run(tree) == fell_back


def test_one_tenant_and_a_dry_run_send_what_they_did(tmp_path, monkeypatch):
    tree = _tree(tmp_path)
    prom = _Prometheus(monkeypatch)
    _run(tree, tenant_filter="t00")
    assert prom.queries == ['tenant:redis_connected_clients:max{tenant="t00"}[7d]',
                            'tenant:redis_memory_used_bytes:max{tenant="t00"}[7d]']
    prom.queries.clear()
    _run(tree, dry_run=True)
    assert prom.queries == []
