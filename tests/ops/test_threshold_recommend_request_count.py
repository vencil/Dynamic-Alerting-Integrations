"""threshold-recommend / threshold-govern read each observed series in
batches of tenants, not once per tenant and key (da-tools refactor W4),
and stop asking once Prometheus stops answering (#4764).

The capacity baseline (`make perf-datools-baseline`) measured 1095 range
queries for 2500 tenants, one per tenant × mapped key. `run_analysis` now
plans the run's queries (a dry run names them), counts each tenant's
samples of a series in one preflight, and reads the series in batches that
hold at most `RANGE_SAMPLE_BUDGET` samples and `BATCH_QUERY_BYTES` of
query, splitting the rows by `tenant`; each key is still measured on its
own tenant's rows by the same client-side engine. These pin the request
count, the two budgets, that the reports are the ones the per-tenant reads
give, and the run-level stop.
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


def _samples(series: str, tenant: str) -> int:
    return sum(len(r["values"]) for r in _series_rows(series, tenant))


class _Prometheus:
    """`threshold_recommend.prometheus_instant`, answering as Prometheus
    does: a range selector `tenant="x"` selects x, `tenant=~"a|b"` each
    tenant the regex matches, every row labelled with its tenant; the
    preflight `sum by (tenant) (count_over_time(series[7d]))` each tenant's
    samples. *fail* (a query → a `QueryError` or None) fails what it names."""

    def __init__(self, monkeypatch, *, fail=lambda promql: None):
        self.queries: list[str] = []

        def instant(prom_url, promql, **_kw):
            self.queries.append(promql)
            if (exc := fail(promql)) is not None:
                raise exc
            if m := re.fullmatch(r"sum by \(tenant\) \(count_over_time\((\S+)\[7d\]\)\)", promql):
                rows = [{"metric": {"tenant": t}, "value": [1_780_000_000, str(n)]}
                        for t in _TENANTS if (n := _samples(m.group(1), t))]
                return _lib_prometheus._vector_rows(
                    {"status": "success", "data": {"resultType": "vector", "result": rows}})
            series = promql.split("{")[0]
            if m := re.search(r'tenant="([^"]*)"', promql):
                tenants = [m.group(1)]
            else:
                rx = re.search(r'tenant=~"([^"]*)"', promql).group(1).replace("\\\\", "\\")
                tenants = [t for t in _TENANTS if re.fullmatch(rx, t)]
            rows = [r for t in tenants for r in _series_rows(series, t)]
            return _lib_prometheus._matrix_rows(
                {"status": "success", "data": {"resultType": "matrix", "result": rows}})
        monkeypatch.setattr(tr, "prometheus_instant", instant)

    def batches(self) -> "list[str]":
        return [q for q in self.queries if "tenant=~" in q]

    def alone(self) -> "list[str]":
        return [q for q in self.queries if 'tenant="' in q]


def _run(tree, **kw):
    return tr.run_analysis(tree, prometheus_url="http://prom:9090", **kw)


def _no_reply(text="timed out"):
    return _lib_prometheus.QueryError(_lib_prometheus.NoReplyText(text))


def _alone_reports(tree, monkeypatch):
    """The reports of the path before W4: every query asked on its own."""
    _Prometheus(monkeypatch, fail=lambda q: _lib_prometheus.QueryError("no") if "count_over_time" in q else None)
    return _run(tree)


def test_each_series_is_read_in_batches_within_the_sample_budget(tmp_path, monkeypatch):
    tree = _tree(tmp_path)
    alone = _alone_reports(tree, monkeypatch)
    monkeypatch.setattr(tr, "RANGE_SAMPLE_BUDGET", 4000)
    prom = _Prometheus(monkeypatch)
    assert _run(tree) == alone
    # One preflight per series planned for more than one tenant.
    assert sum("count_over_time" in q for q in prom.queries) == 2
    for q in prom.batches():
        series = q.split("{")[0]
        rx = re.search(r'tenant=~"([^"]*)"', q).group(1)
        assert sum(_samples(series, t) for t in rx.split("|")) <= 4000, q
    # Per tenant and key it was 15 range queries.
    assert 0 < len(prom.batches()) and len(prom.batches()) + len(prom.alone()) < 15


def test_a_batch_query_stays_within_the_query_bytes(tmp_path, monkeypatch):
    tree = _tree(tmp_path)
    alone = _alone_reports(tree, monkeypatch)
    one = tr._query_bytes(tr._batch_query("tenant:redis_memory_used_bytes:max",
                                          _TENANTS[:2], "7d"))
    monkeypatch.setattr(tr, "BATCH_QUERY_BYTES", one + 4)
    prom = _Prometheus(monkeypatch)
    assert _run(tree) == alone
    assert prom.batches() and all(tr._query_bytes(q) <= one + 4 for q in prom.batches())
    assert all(q.count("|") == 1 for q in prom.batches())


@pytest.mark.parametrize("fails", ["count_over_time", "tenant=~"])
def test_a_preflight_or_batch_that_fails_is_asked_per_tenant(tmp_path, monkeypatch, fails):
    tree = _tree(tmp_path)
    alone = _alone_reports(tree, monkeypatch)
    prom = _Prometheus(monkeypatch, fail=lambda q: (
        _lib_prometheus.QueryError("bad_data", ) if fails in q else None))
    assert _run(tree) == alone
    assert len(prom.alone()) == 15


def _answering(monkeypatch, fix):
    """`_Prometheus`, its answer to each query passed through *fix*."""
    prom = _Prometheus(monkeypatch)
    inner = tr.prometheus_instant
    monkeypatch.setattr(tr, "prometheus_instant",
                        lambda url, promql, **kw: fix(promql, inner(url, promql, **kw)))
    return prom


def test_a_preflight_count_that_is_not_finite_is_asked_per_tenant(tmp_path, monkeypatch):
    """A count that is not a number of samples sizes no batch."""
    tree = _tree(tmp_path)
    alone = _alone_reports(tree, monkeypatch)
    prom = _answering(monkeypatch, lambda q, rows: [
        {**r, "value": [r["value"][0], "NaN"]} for r in rows] if "count_over_time" in q else rows)
    assert _run(tree) == alone
    assert not prom.batches() and len(prom.alone()) == 15


def test_a_batch_answering_a_tenant_it_did_not_ask_is_asked_per_tenant(tmp_path, monkeypatch):
    """Rows of a tenant outside the batch: the batch is not split on a
    guess, its keys are asked on their own."""
    tree = _tree(tmp_path)
    alone = _alone_reports(tree, monkeypatch)
    stranger = {"metric": {"__name__": "x", "tenant": "not-asked"}, "values": [[1_780_000_000, "1"]]}
    prom = _answering(monkeypatch, lambda q, rows: [*rows, stranger] if "tenant=~" in q else rows)
    assert _run(tree) == alone
    assert prom.batches() and len(prom.alone()) == 15


@pytest.mark.parametrize("where", ["count_over_time", "tenant=~"])
def test_a_tenant_label_that_is_not_a_string_is_asked_per_tenant(tmp_path, monkeypatch, where):
    """A `tenant` that is no label value (a list here) neither sizes nor
    splits a batch: the series is asked per tenant, the run goes on."""
    tree = _tree(tmp_path)
    alone = _alone_reports(tree, monkeypatch)
    def fix(q, rows):
        if where not in q or not rows:
            return rows
        first = rows[0]
        return [{**first, "metric": {**first["metric"], "tenant": ["t00"]}}, *rows[1:]] \
            if isinstance(first, dict) else rows
    prom = _answering(monkeypatch, fix)
    assert _run(tree) == alone
    assert len(prom.alone()) == 15


def test_no_reply_stops_every_later_query(tmp_path, monkeypatch):
    """#4764: once Prometheus does not answer, no key waits out its own
    timeout: the rest are reported not asked, and the run is not measured."""
    tree = _tree(tmp_path)
    prom = _Prometheus(monkeypatch, fail=lambda q: _no_reply())
    reports = _run(tree)
    assert len(prom.queries) == 1
    keys = [k for r in reports for k in r.keys if k.queried]
    assert len(keys) == 15 and all(k.query_error for k in keys)
    assert all("not asked: Prometheus stopped answering earlier in this run (timed out)"
               in k.query_error for k in keys)


@pytest.mark.parametrize("status, stops", [(503, True), (502, True), (422, False), (400, False)])
def test_a_server_error_stops_the_run_and_a_query_error_does_not(tmp_path, monkeypatch, status, stops):
    tree = _tree(tmp_path)
    err = _lib_prometheus.QueryError(_lib_prometheus.HttpErrorText(f"HTTP {status}", status))
    prom = _Prometheus(monkeypatch, fail=lambda q: err if 'tenant="t00"' in q
                       or "count_over_time" in q else None)
    _run(tree)
    after = prom.queries[prom.queries.index(next(q for q in prom.queries if "count_over_time" in q)) + 1:]
    assert (after == []) is stops


def test_one_tenant_stops_after_no_reply(tmp_path, monkeypatch):
    tree = _tree(tmp_path)
    prom = _Prometheus(monkeypatch, fail=lambda q: _no_reply())
    report, = _run(tree, tenant_filter="t00")
    assert len(prom.queries) == 1
    assert [bool(k.query_error) for k in report.keys if k.queried] == [True, True]


def test_one_tenant_and_a_dry_run_send_what_they_did(tmp_path, monkeypatch):
    tree = _tree(tmp_path)
    prom = _Prometheus(monkeypatch)
    _run(tree, tenant_filter="t00")
    assert prom.queries == ['tenant:redis_connected_clients:max{tenant="t00"}[7d]',
                            'tenant:redis_memory_used_bytes:max{tenant="t00"}[7d]']
    prom.queries.clear()
    _run(tree, dry_run=True)
    assert prom.queries == []
