"""batch-diagnose reads the tree once, asks Prometheus once per query and
lists the Pods once, whatever the tenant count (da-tools refactor W4).

The capacity baseline (`make perf-datools-baseline`) measured 2502
parse-tree runs and 7500 queries for 2500 tenants: each tenant's chain read
the whole tree again for its `optional_overrides`, and each tenant asked its
own four queries and kubectl. These pin the counts, and that every tenant's
document is still the one it gets when it is checked alone (one tenant is
asked as `diagnose` asks, nothing batched).
"""
from __future__ import annotations

import json
import re
import subprocess

import pytest

from _kubectl_fake import install as install_kubectl  # noqa: E402
import _lib_parse_tree  # noqa: E402
import _lib_prometheus  # noqa: E402
import batch_diagnose as bd  # noqa: E402
import diagnose  # noqa: E402
from _lib_exitcodes import emit_result  # noqa: E402

_REAL_RUN = subprocess.run

#: tenant → (expected rows' (pack, cluster) list, mysql_up rows' (cluster, value),
#: in maintenance, silent severities, Pod phase or None)
_WORLD = {
    "t0": ([("mariadb", "")], [("", "1")], False, [], "Running"),
    "t1": ([("mariadb", "east"), ("mariadb", "west")], [("east", "1"), ("west", "0")],
           False, [], "Running"),
    "t2": ([("mariadb", "")], [("", "0")], False, ["warning"], "Pending"),
    "t3": ([("redis", "")], [], False, ["warning", "critical"], None),
    "t4": ([], [], True, [], None),
    "t5": ([("mariadb", "")], [], True, [], None),
}
_TENANTS = tuple(_WORLD)


#: A matcher on one tenant; `tenant=""` asks for the series that name none.
_ONE_TENANT = r'tenant="([^"]+)"'


def _rows(promql: str) -> list:
    m = re.search(_ONE_TENANT, promql)
    tenants = [m.group(1)] if m else list(_WORLD)
    rows = []
    for t in tenants:
        expected, up, maint, silent, _pod = _WORLD.get(t, ([], [], False, [], None))
        if promql.startswith("tenant_expected_exporter"):
            rows += [{"metric": {"tenant": t, "pack": p,
                                 **({"expected_cluster": c} if c else {})},
                      "value": [0, "1"]} for p, c in expected]
        elif "mysql_up" in promql:
            rows += [{"metric": {"tenant": t, **({"da_cluster": c} if c else {})},
                      "value": [0, v]} for c, v in up]
        elif promql.startswith("user_state_filter") and maint:
            rows.append({"metric": {"tenant": t, "filter": "maintenance"}, "value": [0, "1"]})
        elif promql.startswith("user_silent_mode"):
            rows += [{"metric": {"tenant": t, "target_severity": s}, "value": [0, "1"]}
                     for s in silent]
    return rows


class _World:
    """Prometheus (`diagnose.prometheus_instant`) and kubectl, answering
    from `_WORLD` as the real ones would: a tenant matcher selects that
    tenant's rows, none selects every tenant's, each row labelled."""

    def __init__(self, monkeypatch, *, batch_fails=False):
        self.queries: list[str] = []
        self.kubectl: list[list[str]] = []

        def instant(prom_url, promql, **_kw):
            self.queries.append(promql)
            if batch_fails and not re.search(_ONE_TENANT, promql):
                raise _lib_prometheus.QueryError("refused")
            return _rows(promql)
        monkeypatch.setattr(diagnose, "prometheus_instant", instant)

        def run(cmd, *args, **kwargs):
            if not cmd or str(cmd[0]).rsplit("/", 1)[-1] != "kubectl":
                return _REAL_RUN(cmd, *args, **kwargs)
            argv = [str(a) for a in cmd[1:]]
            self.kubectl.append(argv)
            out = ""
            if argv[:2] == ["get", "pods"]:
                if "-A" in argv:
                    namespaces = list(_WORLD)
                else:
                    namespaces = [argv[argv.index("-n") + 1]]
                out = json.dumps({"items": [
                    {"metadata": {"name": "mariadb-0", "namespace": ns},
                     "status": {"phase": _WORLD[ns][4]}}
                    for ns in namespaces if _WORLD.get(ns, (0,) * 5)[4]]})
            elif argv[:1] == ["logs"]:
                out = "ERROR one\nfine\n"
            return subprocess.CompletedProcess(cmd, 0, out, "")
        install_kubectl(monkeypatch, run)

    def pod_reads(self) -> list[list[str]]:
        return [a for a in self.kubectl if a[:2] == ["get", "pods"]]


@pytest.fixture
def tree(monkeypatch, da_guard_env):
    """main() reads one ConfigMap declaring `_TENANTS`, each with a value
    the root's `optional_overrides` lists — so every chain reads it."""
    monkeypatch.setattr(bd, "read_deployment", lambda namespace, deployment: {
        "metadata": {"name": deployment},
        "spec": {"template": {"spec": {
            "volumes": [{"name": "config", "configMap": {"name": "threshold-config"}}],
            "containers": [{"name": "x", "volumeMounts": [{"name": "config"}]}]}}}})
    files = {"_defaults.yaml": b"defaults:\n  cpu: 50\noptional_overrides:\n  - mem\n",
             "tenants.yaml": ("tenants:\n" + "".join(
                 f"  {t}:\n    cpu: 90\n" for t in _TENANTS)).encode()}
    monkeypatch.setattr(bd, "read_configmap_files", lambda **kw: files)


def _report(capsys, cli_argv, *tenants):
    cli_argv("batch_diagnose", "--tenants", ",".join(tenants),
             "--prometheus", "http://prom:9090", "--json", "--workers", "3")
    rc = emit_result(bd.main())
    doc = json.loads(capsys.readouterr().out)
    for t in doc["tenants"].values():
        t.pop("elapsed_seconds")
    return rc, doc


def _alone(capsys, cli_argv) -> dict:
    """Every tenant's document when it is checked on its own."""
    return {t: _report(capsys, cli_argv, t)[1]["tenants"][t] for t in _TENANTS}


@pytest.mark.usefixtures("tree")
class TestOneReadForEveryTenant:
    def test_the_tree_is_parsed_once_whatever_the_tenant_count(self, monkeypatch):
        runs = []
        real = _lib_parse_tree.load
        monkeypatch.setattr(_lib_parse_tree, "load",
                            lambda *a, **k: runs.append(a) or real(*a, **k))
        tenants, chains = bd.resolve_tenants(bd.read_configmap_files())
        assert tenants == sorted(_TENANTS)
        assert all(c["declared"][:1] == ["mem"] for c in chains.values())
        # One tree-mode document for the run, not one more per tenant.
        assert len(runs) == 1

    def test_each_query_is_sent_once_and_the_pods_listed_once(
            self, monkeypatch, capsys, cli_argv):
        world = _World(monkeypatch)
        rc, doc = _report(capsys, cli_argv, *_TENANTS)
        assert rc == 1   # t1 / t2 are findings
        assert sorted(q.split("{")[0].split("(")[0].strip() for q in world.queries) == [
            "min by", "tenant_expected_exporter", "user_silent_mode", "user_state_filter"]
        assert not [q for q in world.queries if re.search(_ONE_TENANT, q)]
        assert world.pod_reads() == [["get", "pods", "-A", "-l", "app=mariadb", "-o", "json"]]

        alone = _World(monkeypatch)
        assert _alone(capsys, cli_argv) == doc["tenants"]
        # Must-fire: alone, each tenant asks its own queries, and each of
        # the MariaDB tenants its own Pods — t0, t2, t5; t1 is in two
        # clusters and, without --cluster, gets no Pod check (#4884).
        assert len(alone.queries) > 4 and len(alone.pod_reads()) == 3

    def test_a_batched_read_that_fails_is_asked_per_tenant(
            self, monkeypatch, capsys, cli_argv):
        world = _World(monkeypatch, batch_fails=True)
        _rc, doc = _report(capsys, cli_argv, *_TENANTS)
        assert [q for q in world.queries if re.search(_ONE_TENANT, q)], "fell back per tenant"
        # The first batched read that errors stops the rest: a timed-out
        # Prometheus would make each one wait out the same budget, before
        # every tenant is asked on its own anyway.
        assert len([q for q in world.queries if 'tenant="' not in q]) == 1, world.queries
        assert ["get", "pods", "-A", "-l", "app=mariadb", "-o", "json"] not in world.pod_reads()
        _World(monkeypatch)
        assert _alone(capsys, cli_argv) == doc["tenants"]

    def test_one_tenant_is_asked_as_diagnose_asks(self, monkeypatch, capsys, cli_argv):
        world = _World(monkeypatch)
        _report(capsys, cli_argv, "t0")
        assert world.queries and all('tenant="t0"' in q for q in world.queries)
        assert world.pod_reads() == [["get", "pods", "-n", "t0", "-l", "app=mariadb",
                                      "-o", "json"]]
