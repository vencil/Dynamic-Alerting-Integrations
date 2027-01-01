"""Tests for diagnose.py — tenant health check tool."""

import json
import os
import sys
from unittest import mock

import pytest
from _go_refusal import refuses  # noqa: E402  (#3206: the shared refusal)
import yaml

import diagnose  # noqa: E402
import _lib_kubectl  # noqa: E402
from _kubectl_fake import install as install_kubectl  # noqa: E402  (#3349)
from _lib_tenant_values import ServedValuesError  # noqa: E402
import subprocess  # noqa: E402
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from _builtin_layer import BUILTIN_DEFAULTS, BUILTIN_OFF  # noqa: E402  (#3832, #4163)


def _own(inh):
    """*inh* (resolve_inheritance_chain's answer, or --show-inheritance's
    document) without the built-in layer (#3832): its `builtin` chain entry
    and the resolved values that entry supplied. The tests below pin the
    tree's own layers; test_basic_defaults_only pins the built-in one."""
    builtin = {k for c in inh["chain"] if c["layer"] == "builtin" for k in c["keys"]}
    out = dict(inh)
    out["chain"] = [c for c in inh["chain"] if c["layer"] != "builtin"]
    out["resolved"] = {k: v for k, v in inh["resolved"].items() if k not in builtin}
    return out

# #2526: the chain is `da-guard effective`'s answer.
pytestmark = pytest.mark.usefixtures("da_guard_env")


# ---------------------------------------------------------------------------
# pod_phase / mariadb_logs — the cluster reads, through _lib_kubectl (#3349)
# ---------------------------------------------------------------------------

def _kubectl_answers(monkeypatch, rc=0, stdout="", stderr=""):
    """Every `kubectl` the `_lib_kubectl` runner starts answers as given;
    returns the recorded (argv, kwargs) pairs."""
    calls = []

    def fake(cmd, **kw):
        calls.append((cmd, kw))
        return subprocess.CompletedProcess(cmd, rc, stdout, stderr)
    install_kubectl(monkeypatch, fake)
    return calls


class TestKubectlReads:
    """pod_phase() / mariadb_logs(): what used to be run_cmd's two kubectl
    calls. No shell (an argv list, as run_cmd required); an answer is its
    text; a read with no answer is KubectlError — it used to be None, which
    check() read as "Pod not found" / no log."""

    def test_pod_phase_is_running_only_when_every_pod_is(self, monkeypatch):
        """#4763: every Pod of the namespaces, as the exporter query is
        healthy only when every exporter is — one Pending is the phase."""
        calls = _kubectl_answers(monkeypatch, stdout=json.dumps(
            {"items": [{"status": {"phase": "Running"}}, {"status": {"phase": "Pending"}}]}))
        assert diagnose.pod_phase("db-a") == "Pending"
        (cmd, kw), = calls
        assert cmd == ["kubectl", "get", "pods", "-n", "db-a", "-l", "app=mariadb",
                       "-o", "json"]
        assert not kw.get("shell")
        assert kw["timeout"] == diagnose.KUBECTL_TIMEOUT_S

    def test_no_pod_listed_is_none(self, monkeypatch):
        """The one case that is "Pod not found": kubectl answered, listing none."""
        _kubectl_answers(monkeypatch, stdout=json.dumps({"kind": "List", "items": []}))
        assert diagnose.pod_phase("db-a") is None

    def test_a_forbidden_read_is_no_answer_not_no_pod(self, monkeypatch):
        """kubectl prints an empty List on stdout even when the list is
        forbidden (rc 1): that is no answer, never "no Pod"."""
        _kubectl_answers(monkeypatch, rc=1, stdout=json.dumps({"kind": "List", "items": []}),
                         stderr='Error from server (Forbidden): pods is forbidden: '
                                'User "nobody" cannot list resource "pods"')
        with pytest.raises(_lib_kubectl.KubectlError, match=r"\(exit 1\).*Forbidden"):
            diagnose.pod_phase("db-a")

    def test_mariadb_logs_is_the_log_text(self, monkeypatch):
        calls = _kubectl_answers(monkeypatch, stdout="a\nERROR b\n")
        assert diagnose.mariadb_logs("db-a") == "a\nERROR b\n"
        (cmd, kw), = calls
        assert cmd == ["kubectl", "logs", "-n", "db-a", "deploy/mariadb", "-c", "mariadb",
                       "--tail=20"]
        assert not kw.get("shell")

    def test_a_failed_logs_read_raises(self, monkeypatch):
        _kubectl_answers(monkeypatch, rc=1, stderr="Error from server (NotFound): "
                                                   'deployments.apps "mariadb" not found')
        with pytest.raises(_lib_kubectl.KubectlError, match="kubectl logs deploy/mariadb"):
            diagnose.mariadb_logs("db-a")


# ---------------------------------------------------------------------------
# query_prometheus
# ---------------------------------------------------------------------------

class TestQueryPrometheus:
    """Tests for query_prometheus() — now uses prometheus_instant from _lib_prometheus."""

    def test_success(self, monkeypatch):
        fake = lambda prom_url, promql: ([{"value": [0, "42"]}], None)
        monkeypatch.setattr(diagnose, "query_prometheus", fake)
        results, err = diagnose.query_prometheus("http://prom:9090", "up")
        assert err is None
        assert results[0]["value"][1] == "42"

    def test_error_returns_none(self, monkeypatch):
        fake = lambda prom_url, promql: (None, "connection refused")
        monkeypatch.setattr(diagnose, "query_prometheus", fake)
        results, err = diagnose.query_prometheus("http://prom:9090", "up")
        assert results is None
        assert "connection refused" in err


# ---------------------------------------------------------------------------
# _h (bilingual help)
# ---------------------------------------------------------------------------

class TestHelp:
    """Tests for _h() helper."""

    def test_returns_string(self):
        result = diagnose._h("description")
        assert isinstance(result, str)
        assert len(result) > 0

    def test_all_keys_accessible(self):
        for key in diagnose._HELP:
            assert isinstance(diagnose._h(key), str)


# ---------------------------------------------------------------------------
# lookup_tenant_profile
# ---------------------------------------------------------------------------

class TestLookupTenantProfile:
    """Tests for lookup_tenant_profile(): the profile the exporter BINDS
    (`da-guard effective`'s `profile`, #2526), None for none."""

    @staticmethod
    def _tree(tmp_path, **files):
        (tmp_path / "_defaults.yaml").write_text("defaults:\n  cpu: 50\n", encoding="utf-8")
        for name, body in files.items():
            (tmp_path / name).write_text(body, encoding="utf-8")
        return str(tmp_path)

    def test_no_config_dir(self):
        assert diagnose.lookup_tenant_profile("db-a", None) is None

    def test_nonexistent_dir(self):
        """#1524: a given dir that is not there refuses, not None."""
        with pytest.raises(diagnose.CallerError) as exc:
            diagnose.lookup_tenant_profile("db-a", "/nonexistent/path")
        assert exc.value.reason == "dir_not_found"

    def test_finds_profile_in_tenants_block(self, tmp_path):
        d = self._tree(tmp_path, **{
            "_profiles.yaml": "profiles:\n  high-load:\n    cpu: 95\n",
            "multi.yaml": "tenants:\n  db-a:\n    _profile: high-load\n    cpu: 90\n"})
        assert diagnose.lookup_tenant_profile("db-a", d) == "high-load"

    def test_a_file_without_tenants_declares_no_tenant(self, tmp_path, capsys):
        """The exporter reads a non-`_` file only through its `tenants:`
        mapping (the old flat reader took the file name as the tenant id)."""
        d = self._tree(tmp_path, **{
            "_profiles.yaml": "profiles:\n  low-load:\n    cpu: 10\n",
            "db-b.yaml": "_profile: low-load\nmem: 80\n"})
        with pytest.raises(diagnose.TenantNotFoundError, match="no tenant 'db-b'"):
            diagnose.lookup_tenant_profile("db-b", d)
        err = capsys.readouterr().err
        assert "WARN: db-b.yaml: declares no tenant" in err, err

    def test_an_unknown_profile_binds_nothing_and_says_so(self, tmp_path, capsys):
        d = self._tree(tmp_path, **{
            "db-a.yaml": "tenants:\n  db-a:\n    _profile: nonexistent\n    mem: 80\n"})
        assert diagnose.lookup_tenant_profile("db-a", d) is None
        assert "_profile 'nonexistent' binds no profile" in capsys.readouterr().err

    def test_skips_hidden_files(self, tmp_path):
        d = self._tree(tmp_path, **{".hidden.yaml": "tenants:\n  .hidden:\n    _profile: x\n"})
        with pytest.raises(diagnose.TenantNotFoundError):
            diagnose.lookup_tenant_profile(".hidden", d)

    def test_skips_non_yaml_files(self, tmp_path):
        d = self._tree(tmp_path, **{"readme.txt": "not yaml"})
        with pytest.raises(diagnose.TenantNotFoundError):
            diagnose.lookup_tenant_profile("readme", d)

    @pytest.mark.parametrize("body", [": : : invalid", "- item1\n- item2\n"],
                             ids=["bad-syntax", "not-a-mapping"])
    def test_a_file_the_exporter_drops_fails_closed(self, tmp_path, body):
        """#2526: no answer from a partial read — the exporter drops the
        file, so the lookup raises (the CLI exits 2) instead of skipping it."""
        d = self._tree(tmp_path, **{"bad.yaml": body})
        with refuses("bad.yaml"):
            diagnose.lookup_tenant_profile("bad", d)

    def test_tenant_not_found(self, tmp_path):
        """#1524: the tree has no such tenant — refused (rc 2), not None."""
        d = self._tree(tmp_path, **{"multi.yaml": "tenants:\n  db-a:\n    cpu: 90\n"})
        with pytest.raises(diagnose.TenantNotFoundError) as exc:
            diagnose.lookup_tenant_profile("db-z", d)
        assert exc.value.reason == "tenant_not_found"

    def test_no_profile_key(self, tmp_path):
        d = self._tree(tmp_path, **{"db-a.yaml": "tenants:\n  db-a:\n    cpu: 90\n"})
        assert diagnose.lookup_tenant_profile("db-a", d) is None

    def test_skips_directories(self, tmp_path):
        """A directory with a config file's name is one the route generator
        refuses the tree on: the lookup refuses the run, naming it (#3206)."""
        (tmp_path / "subdir.yaml").mkdir()
        d = self._tree(tmp_path, **{"a.yaml": "tenants:\n  db-a:\n    cpu: 1\n"})
        with refuses("subdir.yaml"):
            diagnose.lookup_tenant_profile("subdir", d)


# ---------------------------------------------------------------------------
# resolve_inheritance_chain
# ---------------------------------------------------------------------------

class TestResolveInheritanceChain:
    """Tests for resolve_inheritance_chain()."""

    def test_returns_none_for_no_config_dir(self):
        assert diagnose.resolve_inheritance_chain("db-a", None) is None

    def test_refuses_a_nonexistent_dir(self):
        """#1524: it used to be None, which the CLI exited 0 on."""
        with pytest.raises(diagnose.CallerError) as exc:
            diagnose.resolve_inheritance_chain("db-a", "/nonexistent")
        assert exc.value.reason == "dir_not_found"

    def test_basic_defaults_only(self, tmp_path):
        defaults = {"defaults": {"cpu": 80, "mem": 70}}
        (tmp_path / "_defaults.yaml").write_text(yaml.safe_dump(defaults), encoding="utf-8")
        (tmp_path / "db-a.yaml").write_text("tenants:\n  db-a: {}\n", encoding="utf-8")

        result = diagnose.resolve_inheritance_chain("db-a", str(tmp_path))
        assert result is not None
        assert result["profile_name"] is None
        assert result["resolved"]["cpu"] == 80
        # #3832: the built-in layer comes first, supplying every
        # default-armed key at the platform's value, without a file.
        assert result["chain"] == [
            {"layer": "builtin", "source": "(built-in)", "keys": BUILTIN_DEFAULTS},
            {"layer": "defaults", "source": "_defaults.yaml", "keys": {"cpu": 80, "mem": 70}}]

    def test_full_three_layers(self, tmp_path):
        # Layer 1: defaults
        (tmp_path / "_defaults.yaml").write_text(
            yaml.safe_dump({"defaults": {"cpu": 80, "mem": 70, "disk": 90}}),
            encoding="utf-8",
        )
        # Layer 2: profiles
        (tmp_path / "_profiles.yaml").write_text(
            yaml.safe_dump({"profiles": {"high-load": {"cpu": 95, "net": 60}}}),
            encoding="utf-8",
        )
        # Layer 3: tenant with profile ref
        (tmp_path / "db-a.yaml").write_text(
            yaml.safe_dump({"tenants": {"db-a": {"_profile": "high-load", "cpu": 99}}}),
            encoding="utf-8",
        )

        result = diagnose.resolve_inheritance_chain("db-a", str(tmp_path))
        assert result["profile_name"] == "high-load"
        # cpu: tenant override wins (99), not profile (95) or default (80)
        assert result["resolved"]["cpu"] == 99
        # net: from profile (fill-in)
        assert result["resolved"]["net"] == 60  # no /metrics row: /effective's value
        # mem, disk: from defaults
        assert result["resolved"]["mem"] == 70
        assert result["resolved"]["disk"] == 90

        # Chain has 3 layers, each listing the keys it supplies (and the
        # built-in layer, #3832, which _own takes out)
        assert _own(result)["chain"] == [
            {"layer": "defaults", "source": "_defaults.yaml", "keys": {"disk": 90, "mem": 70}},
            {"layer": "profile", "source": "_profiles.yaml → high-load", "keys": {"net": 60}},
            {"layer": "tenant", "source": "db-a.yaml", "keys": {"cpu": 99}},
        ]

    def test_tenant_in_multi_tenant_file(self, tmp_path):
        (tmp_path / "_defaults.yaml").write_text(
            yaml.safe_dump({"defaults": {"cpu": 50}}),
            encoding="utf-8",
        )
        multi = {"tenants": {"db-a": {"cpu": 75}, "db-b": {"cpu": 60}}}
        (tmp_path / "tenants.yaml").write_text(yaml.safe_dump(multi), encoding="utf-8")

        result = diagnose.resolve_inheritance_chain("db-a", str(tmp_path))
        assert result["resolved"]["cpu"] == 75
        assert result["chain"][-1]["source"] == "tenants.yaml"

    def test_invalid_defaults_fails_closed(self, tmp_path):
        """#2526: was a WARN and a chain without the defaults layer; the
        exporter drops the file, so the chain is not answered at all."""
        (tmp_path / "_defaults.yaml").write_text(": : bad", encoding="utf-8")
        (tmp_path / "db-a.yaml").write_text("tenants:\n  db-a:\n    cpu: 50\n",
                                            encoding="utf-8")
        with refuses("_defaults.yaml"):
            diagnose.resolve_inheritance_chain("db-a", str(tmp_path))

    def test_no_profiles_file(self, tmp_path):
        (tmp_path / "_defaults.yaml").write_text(
            yaml.safe_dump({"defaults": {"cpu": 50}}), encoding="utf-8")
        (tmp_path / "db-a.yaml").write_text(
            yaml.safe_dump({"tenants": {"db-a": {"_profile": "nonexistent", "mem": 80}}}),
            encoding="utf-8")

        result = diagnose.resolve_inheritance_chain("db-a", str(tmp_path))
        assert result["profile_name"] is None   # bound to none
        assert result["resolved"]["mem"] == 80  # no /metrics row: /effective's value
        assert [c["layer"] for c in _own(result)["chain"]] == ["defaults", "tenant"]

    def test_a_tenant_below_the_root_is_found(self, tmp_path):
        """The exporter's tree is hierarchical; the old reader was flat."""
        (tmp_path / "_defaults.yaml").write_text("defaults:\n  cpu: 50\n  mem: 1\n",
                                                 encoding="utf-8")
        (tmp_path / "eu").mkdir()
        (tmp_path / "eu" / "_defaults.yaml").write_text("defaults:\n  cpu: 60\n",
                                                        encoding="utf-8")
        (tmp_path / "eu" / "db-a.yaml").write_text("tenants:\n  db-a:\n    mem: 2\n",
                                                   encoding="utf-8")
        result = _own(diagnose.resolve_inheritance_chain("db-a", str(tmp_path)))  # #3832
        assert result["resolved"] == {"cpu": 60, "mem": 2}
        assert result["chain"] == [
            {"layer": "defaults", "source": "eu/_defaults.yaml", "keys": {"cpu": 60}},
            {"layer": "tenant", "source": "eu/db-a.yaml", "keys": {"mem": 2}},
        ]

    def test_a_tenant_null_falls_back_to_the_default(self, tmp_path):
        """A tenant null is "not written": /metrics serves the default, and so
        does `resolved` (#2420)."""
        (tmp_path / "_defaults.yaml").write_text("defaults:\n  mysql_connections: 80\n", encoding="utf-8")
        (tmp_path / "db-a.yaml").write_text("tenants:\n  db-a:\n    mysql_connections: null\n",
                                            encoding="utf-8")
        result = diagnose.resolve_inheritance_chain("db-a", str(tmp_path))
        assert result["resolved"]["mysql_connections"] == 80, result["resolved"]

    def test_declared_is_the_root_optional_overrides(self, tmp_path):
        (tmp_path / "_defaults.yaml").write_text(
            "defaults:\n  cpu: 50\noptional_overrides:\n  - oracle_x\n  - 123\n  - ~\n",
            encoding="utf-8")
        (tmp_path / "db-a.yaml").write_text("tenants:\n  db-a: {}\n", encoding="utf-8")
        result = diagnose.resolve_inheritance_chain("db-a", str(tmp_path))
        # #4163: the root's listing first, then every key the built-in layer
        # values off that the tenant has no value for.
        assert result["declared"] == ["oracle_x", "123", *sorted(BUILTIN_OFF)]
        assert "oracle_x" not in result["resolved"]

    def test_declared_ignores_a_nested_only_defaults_carrier(self, tmp_path):
        """The exporter reads `optional_overrides` from the ROOT carrier only;
        a tree whose only `_defaults.yaml` is in a subdirectory declares none."""
        (tmp_path / "team").mkdir()
        (tmp_path / "team" / "_defaults.yaml").write_text(
            "defaults:\n  cpu: 50\noptional_overrides:\n  - zz\n", encoding="utf-8")
        (tmp_path / "team" / "db-a.yaml").write_text("tenants:\n  db-a: {}\n",
                                                     encoding="utf-8")
        result = diagnose.resolve_inheritance_chain("db-a", str(tmp_path))
        # #4163: no listing is read, but the built-in layer's off keys are
        # declared whatever the tree writes.
        assert result["declared"] == sorted(BUILTIN_OFF)


# ---------------------------------------------------------------------------
# _format_chain_summary
# ---------------------------------------------------------------------------

class TestFormatChainSummary:
    """Tests for _format_chain_summary()."""

    def test_basic(self):
        inheritance = {
            "chain": [
                {"layer": "defaults", "source": "_defaults.yaml",
                 "keys": {"cpu": 80, "mem": 70}},
                {"layer": "tenant", "source": "db-a.yaml",
                 "keys": {"cpu": 99}},
            ],
            "resolved": {"cpu": 99, "mem": 70},
            "profile_name": None,
        }
        summary = diagnose._format_chain_summary(inheritance)
        assert summary["resolved_count"] == 2
        assert len(summary["layers"]) == 2
        assert summary["layers"][0]["key_count"] == 2
        assert summary["layers"][1]["key_count"] == 1
        assert summary["profile"] is None

    def test_empty(self):
        summary = diagnose._format_chain_summary({})
        assert summary["resolved_count"] == 0
        assert summary["layers"] == []


# ---------------------------------------------------------------------------
# check()
# ---------------------------------------------------------------------------

# issue 1513（本輪決策 N2）：Pod／exporter 兩項只對宣告了 mariadb 的租戶執行，
# check() 先查 tenant_expected_exporter。這組測試描述 MariaDB 租戶，所以第一個
# 回應固定是它；非 MariaDB 與沒宣告的情境在 test_diagnose_expected_exporters_and_exit.py。
_MARIADB = ([{"metric": {"tenant": "db-a", "pack": "mariadb"}, "value": [0, "1"]}], None)


def _mariadb_then(results, err):
    def fake(_url, query):
        if query.startswith("tenant_expected_exporter"):
            return _MARIADB
        return results, err
    return fake


class TestCheck:
    """Tests for check() — the main health check function.

    query_prometheus now returns (results, error) tuples via query_prometheus_instant.
    The two cluster reads are their own seams (#3349): `pod_phase` (patched per
    test) and `mariadb_logs` (the `logs` fixture: no ERROR line unless a test
    sets one).
    """

    @pytest.fixture(autouse=True)
    def logs(self, monkeypatch):
        fake = mock.Mock(return_value="")
        monkeypatch.setattr(diagnose, "mariadb_logs", fake)
        return fake

    @mock.patch("diagnose.pod_phase")
    @mock.patch("diagnose.query_prometheus")
    def test_healthy(self, mock_qp, mock_pod, capsys):
        mock_pod.return_value = "Running"
        mock_qp.side_effect = [
            _MARIADB,                                       # tenant_expected_exporter
            ([{"value": [1700000000, "1"]}], None),       # mysql_up
            ([], None),                                     # maintenance
            ([], None),                                     # silent
        ]

        out = diagnose.check("db-a", "http://prom:9090")
        assert out["status"] == "healthy"
        assert out["tenant"] == "db-a"

    @mock.patch("diagnose.pod_phase")
    @mock.patch("diagnose.query_prometheus")
    def test_exporter_is_read_by_tenant_not_instance(self, mock_qp, mock_pod):
        """#3720 / #3680: instance is <pod IP>:<port> now; a query by
        `instance="<tenant>"` answers nothing and reports every healthy
        tenant DOWN."""
        mock_pod.return_value = "Running"
        mock_qp.side_effect = [_MARIADB, ([{"value": [1700000000, "1"]}], None),
                               ([], None), ([], None)]
        diagnose.check("db-a", "http://prom:9090")
        query = mock_qp.call_args_list[1].args[1]
        assert 'tenant="db-a"' in query and 'job="tenant-exporters"' in query, query
        assert "instance=" not in query, query

    @mock.patch("diagnose.pod_phase")
    @mock.patch("diagnose.query_prometheus")
    def test_check_writes_nothing_to_stdout(
        self, mock_qp, mock_pod, capsys,
    ):
        """check() 交回文件、不寫 stdout（#3216：CLI 的文件由 run() 編碼寫出）。

        ⛔ 理由在 check() 的 docstring 裡：呼叫端（batch-diagnose 的 worker
        執行緒）因此不必捕捉 stdout；唯一的捕捉手段 `contextlib.redirect_stdout`
        換的是行程全域的 `sys.stdout`，平行呼叫時會把真 stdout 弄丟。

        兩個方向都斷言：文件**交回來了**，而且**沒有**同時漏到 stdout ——
        少了後半，一個「回傳也印出」的實作會照樣通過。
        """
        mock_pod.return_value = "Running"
        mock_qp.side_effect = [
            _MARIADB,                                       # tenant_expected_exporter
            ([{"value": [1700000000, "1"]}], None),       # mysql_up
            ([], None),                                     # maintenance
            ([], None),                                     # silent
        ]

        before = sys.stdout
        doc = diagnose.check("db-a", "http://prom:9090")

        assert doc["tenant"] == "db-a"
        assert capsys.readouterr().out == "", "check() 不得寫 stdout"
        assert sys.stdout is before, "check() 不得改動行程全域的 sys.stdout"

    @pytest.mark.parametrize("failing", ["maintenance", "silent"])
    @mock.patch("diagnose.pod_phase")
    @mock.patch("diagnose.query_prometheus")
    def test_mode_query_not_answered_is_not_normal(self, mock_qp, mock_pod, capsys,
                                                    failing):
        """#3133：模式查詢沒得到回答 → 模式是 unknown、點名查詢失敗（rc 2）；
        以前吞掉、照報 normal / healthy、rc 0。"""
        mock_pod.return_value = "Running"
        maint = (None, "connection refused") if failing == "maintenance" else ([], None)
        side = [_MARIADB, ([{"value": [1700000000, "1"]}], None), maint]
        if failing == "silent":
            side.append((None, "connection refused"))
        mock_qp.side_effect = side
        doc = out = diagnose.check("db-a", "http://prom:9090")
        assert out["status"] == "error", out
        assert out["operational_mode"] == "unknown", out
        assert any(i.startswith(diagnose.PROMETHEUS_FAILURE) for i in out["issues"]), out
        assert diagnose.exit_code(doc) == 2

    @mock.patch("diagnose.pod_phase")
    @mock.patch("diagnose.query_prometheus")
    def test_pod_not_found(self, mock_qp, mock_pod, capsys):
        """kubectl answered and lists no Pod — the only "Pod not found"; a read
        with no answer is KubectlError (TestKubectlReads)."""
        mock_pod.return_value = None
        mock_qp.side_effect = _mariadb_then(None, "query failed")

        out = diagnose.check("db-a", "http://prom:9090")
        assert out["status"] == "error"
        assert "Pod not found" in out["issues"]

    @mock.patch("diagnose.pod_phase")
    @mock.patch("diagnose.query_prometheus")
    def test_pod_not_running(self, mock_qp, mock_pod, capsys, logs):
        mock_pod.return_value = "Pending"
        logs.return_value = "ERROR log line\nERROR another"
        mock_qp.side_effect = _mariadb_then(None, "query failed")

        out = diagnose.check("db-a", "http://prom:9090")
        assert out["status"] == "error"
        assert any("Pending" in i for i in out["issues"])

    @mock.patch("diagnose.pod_phase")
    @mock.patch("diagnose.query_prometheus")
    def test_exporter_down(self, mock_qp, mock_pod, capsys):
        mock_pod.return_value = "Running"  # pod ok; the log fetch is the fixture's
        mock_qp.side_effect = [
            _MARIADB,                                       # tenant_expected_exporter
            ([{"value": [0, "0"]}], None),  # mysql_up value "0" = DOWN
            ([], None),                       # maintenance
            ([], None),                       # silent
        ]

        out = diagnose.check("db-a", "http://prom:9090")
        assert out["status"] == "error"
        assert any("Exporter" in i for i in out["issues"])

    @mock.patch("diagnose.pod_phase")
    @mock.patch("diagnose.query_prometheus")
    def test_prometheus_query_fails(self, mock_qp, mock_pod, capsys):
        mock_pod.return_value = "Running"
        mock_qp.side_effect = _mariadb_then(None, "connection refused")

        out = diagnose.check("db-a", "http://prom:9090")
        assert out["status"] == "error"
        assert any("Prometheus" in i for i in out["issues"])

    @mock.patch("diagnose.pod_phase")
    @mock.patch("diagnose.query_prometheus")
    def test_maintenance_mode(self, mock_qp, mock_pod, capsys):
        mock_pod.return_value = "Running"
        mock_qp.side_effect = [
            _MARIADB,                                       # tenant_expected_exporter
            ([{"value": [1700000000, "1"]}], None),        # mysql_up
            ([{"value": [1700000000, "1"]}], None),        # maintenance active
        ]

        out = diagnose.check("db-a", "http://prom:9090")
        assert out["status"] == "healthy"
        assert out["operational_mode"] == "maintenance"

    @mock.patch("diagnose.pod_phase")
    @mock.patch("diagnose.query_prometheus")
    def test_silent_mode_all(self, mock_qp, mock_pod, capsys):
        mock_pod.return_value = "Running"
        mock_qp.side_effect = [
            _MARIADB,                                       # tenant_expected_exporter
            ([{"value": [1700000000, "1"]}], None),        # mysql_up
            ([], None),                                     # maintenance (empty)
            ([                                              # silent mode: both severities
                {"metric": {"target_severity": "warning"}, "value": [1700000000, "1"]},
                {"metric": {"target_severity": "critical"}, "value": [1700000000, "1"]},
            ], None),
        ]

        out = diagnose.check("db-a", "http://prom:9090")
        assert out["operational_mode"] == "silent:all"

    @mock.patch("diagnose.pod_phase")
    @mock.patch("diagnose.query_prometheus")
    def test_silent_mode_single_severity(self, mock_qp, mock_pod, capsys):
        mock_pod.return_value = "Running"
        mock_qp.side_effect = [
            _MARIADB,                                       # tenant_expected_exporter
            ([{"value": [1700000000, "1"]}], None),        # mysql_up
            ([], None),                                     # no maintenance
            ([{"metric": {"target_severity": "warning"}, "value": [1700000000, "1"]}], None),
        ]

        out = diagnose.check("db-a", "http://prom:9090")
        assert out["operational_mode"] == "silent:warning"

    @mock.patch("diagnose.pod_phase")
    @mock.patch("diagnose.query_prometheus")
    def test_with_config_dir(self, mock_qp, mock_pod, capsys, tmp_path):
        mock_pod.return_value = "Running"
        mock_qp.side_effect = [
            _MARIADB,                                       # tenant_expected_exporter
            ([{"value": [1700000000, "1"]}], None),        # mysql_up
            ([], None),                                     # maintenance
            ([], None),                                     # silent
        ]
        # Create config files
        (tmp_path / "_defaults.yaml").write_text(
            yaml.safe_dump({"defaults": {"cpu": 80}}), encoding="utf-8")
        (tmp_path / "db-a.yaml").write_text(
            yaml.safe_dump({"tenants": {"db-a": {"_profile": "prod", "cpu": 95}}}),
            encoding="utf-8")
        (tmp_path / "_profiles.yaml").write_text(
            yaml.safe_dump({"profiles": {"prod": {"mem": 90}}}), encoding="utf-8")

        out = diagnose.check("db-a", "http://prom:9090", config_dir=str(tmp_path))
        assert out["status"] == "healthy"
        assert out["profile"] == "prod"
        assert "inheritance_chain" in out

    @mock.patch("diagnose.pod_phase")
    @mock.patch("diagnose.query_prometheus")
    def test_metrics_check_exception(self, mock_qp, mock_pod, capsys):
        """Exception during Prometheus query is caught gracefully."""
        mock_pod.return_value = "Running"
        # First call (mysql_up) raises, caught by except Exception
        mock_qp.side_effect = [
            _MARIADB,                                       # tenant_expected_exporter
            Exception("connection error"),
            ([], None),  # maintenance
            ([], None),  # silent
        ]

        out = diagnose.check("db-a", "http://prom:9090")
        assert out["status"] == "error"
        assert any("Metrics check failed" in i for i in out["issues"])

    @mock.patch("diagnose.pod_phase")
    @mock.patch("diagnose.query_prometheus")
    def test_error_with_logs(self, mock_qp, mock_pod, capsys, logs):
        """Error result includes recent ERROR logs."""
        mock_pod.return_value = None  # pod check fails
        logs.return_value = "2024-01-01 ERROR crash\n2024-01-01 INFO ok\n2024-01-01 ERROR oom"
        mock_qp.side_effect = _mariadb_then(None, "query failed")

        out = diagnose.check("db-a", "http://prom:9090")
        assert out["status"] == "error"
        assert len(out["recent_logs"]) <= 3
        assert all("ERROR" in log for log in out["recent_logs"])
        logs.assert_called_once_with("db-a", {"db-a": None})


# ============================================================
# #1982: a root platform file's `tenants:` block
# ============================================================

class TestPlatformTenantBlock:
    """The platform's per-tenant DEFAULT: the tenant file wins key by key,
    whatever either file is called, and a platform file cannot create a
    tenant. `tx.yaml` sorts AFTER `_defaults.yaml` and `TX.yaml` BEFORE it;
    the reader used to take the first file in name order and stop, so the
    two spellings gave opposite answers."""

    _PLATFORM = ("defaults:\n  mysql_connections: 80\n"
                 "tenants:\n  tx:\n    mysql_connections: '60'\n    _profile: p1\n")

    @pytest.fixture(autouse=True)
    def _profiles(self, tmp_path):
        # #2526: `profile_name` is the profile the exporter BINDS.
        (tmp_path / "_profiles.yaml").write_text(
            "profiles:\n  p1: {k: 1}\n  p2: {k: 2}\n  good: {k: 3}\n  bad: {k: 4}\n",
            encoding="utf-8")

    @pytest.mark.parametrize("fname", ["tx.yaml", "TX.yaml", "0tx.yaml"])
    def test_tenant_file_wins_whatever_its_name(self, tmp_path, fname):
        (tmp_path / "_defaults.yaml").write_text(self._PLATFORM, encoding="utf-8")
        (tmp_path / fname).write_text(
            "tenants:\n  tx:\n    mysql_connections: '70'\n    _profile: p2\n",
            encoding="utf-8")
        chain = diagnose.resolve_inheritance_chain("tx", str(tmp_path))
        assert chain["resolved"]["mysql_connections"] == 70  # served (#2526)
        assert diagnose.lookup_tenant_profile("tx", str(tmp_path)) == "p2"

    def test_platform_value_kept_when_tenant_file_is_silent(self, tmp_path):
        (tmp_path / "_defaults.yaml").write_text(self._PLATFORM, encoding="utf-8")
        (tmp_path / "tx.yaml").write_text("tenants:\n  tx: {}\n", encoding="utf-8")
        chain = diagnose.resolve_inheritance_chain("tx", str(tmp_path))
        assert chain["resolved"]["mysql_connections"] == 60
        assert diagnose.lookup_tenant_profile("tx", str(tmp_path)) == "p1"

    def test_platform_file_cannot_create_a_tenant(self, tmp_path):
        (tmp_path / "_defaults.yaml").write_text(self._PLATFORM, encoding="utf-8")
        # #2526: the exporter has no tenant tx, so there is no chain (the
        # old reader answered with the defaults alone); #1524: refused.
        for lookup in (diagnose.resolve_inheritance_chain, diagnose.lookup_tenant_profile):
            with pytest.raises(diagnose.TenantNotFoundError, match="no tenant 'tx'"):
                lookup("tx", str(tmp_path))

    def test_unselected_carrier_spelling_is_not_read(self, tmp_path):
        """`_defaults.yaml` + `_defaults.yml`: only the selected `.yaml` is
        read by any plane (#1674). Merging every root file let the unread
        `.yml` override it (blind review: 61/good before, 62/bad after)."""
        (tmp_path / "_defaults.yaml").write_text(
            "defaults:\n  mysql_connections: 80\n"
            "tenants:\n  tx:\n    mysql_connections: '61'\n    _profile: good\n",
            encoding="utf-8")
        (tmp_path / "_defaults.yml").write_text(
            "defaults:\n  mysql_connections: 80\n"
            "tenants:\n  tx:\n    mysql_connections: '62'\n    _profile: bad\n",
            encoding="utf-8")
        (tmp_path / "tx.yaml").write_text("tenants:\n  tx: {}\n", encoding="utf-8")
        chain = diagnose.resolve_inheritance_chain("tx", str(tmp_path))
        assert chain["resolved"]["mysql_connections"] == 61
        assert diagnose.lookup_tenant_profile("tx", str(tmp_path)) == "good"


# ---------------------------------------------------------------------------
# #1522: lookup_tenant_profile and check() read conf.d through the chain
# ---------------------------------------------------------------------------

class TestProfileLookupSharesTheChainRead:
    """`lookup_tenant_profile` is a view over the chain, and `check()` reads
    the directory once. #2526: a file the exporter's load drops is no longer
    skipped with a WARN — the read fails closed (ParseFailedError; the CLI
    exits 2), so no answer is given from a partial tree."""

    @staticmethod
    def _confd(tmp_path, broken=False):
        (tmp_path / "_defaults.yaml").write_text(
            "defaults:\n  mysql_connections: 80\n"
            "tenants:\n  tx:\n    _profile: gold\n", encoding="utf-8")
        (tmp_path / "tx.yaml").write_text(
            "tenants:\n  tx:\n    mysql_connections: 70\n", encoding="utf-8")
        (tmp_path / "_profiles.yaml").write_text(
            "profiles:\n  gold:\n    mysql_slow_queries: 60\n", encoding="utf-8")
        if broken:
            # Another tenant's file that does not parse.
            (tmp_path / "broken.yaml").write_text(
                "tenants:\n  other:\n    _profile: [unclosed\n", encoding="utf-8")
        return str(tmp_path)

    def test_another_tenants_broken_file_fails_closed(self, tmp_path):
        d = self._confd(tmp_path, broken=True)
        with refuses("broken.yaml"):
            diagnose.lookup_tenant_profile("tx", d)
        with refuses("broken.yaml"):
            self._check(d)

    def test_answer_is_the_chains_profile_name(self, tmp_path):
        d = self._confd(tmp_path)
        chain = diagnose.resolve_inheritance_chain("tx", d)
        assert "skipped_unusable_files" not in chain
        assert diagnose.lookup_tenant_profile("tx", d) == chain["profile_name"] == "gold"

    @staticmethod
    def _check(d):
        with mock.patch.object(diagnose, "tenant_expected_kind",
                               return_value=(None, None)), \
                mock.patch.object(diagnose, "query_prometheus",
                                  return_value=([], None)):
            return diagnose.check("tx", "http://prom:9090",
                                  config_dir=d)

    def test_check_resolves_the_chain_once(self, tmp_path):
        """Counts chain reads from `check()` — the profile comes from that
        one read, not from a second `lookup_tenant_profile` call over the
        same files. #3751: the read is `_resolve_chain` (what
        `resolve_inheritance_chain` runs once the path is judged, and what
        `main` runs on the tree it judged), so that is what is counted."""
        d = self._confd(tmp_path)
        real = diagnose._resolve_chain
        with mock.patch.object(diagnose, "_resolve_chain",
                               wraps=real) as spy:
            result = self._check(d)
        assert spy.call_count == 1
        assert result["profile"] == "gold"
        assert "skipped_unusable_files" not in result["inheritance_chain"]

    # A value of the wrong type that the exporter's typed decode refuses:
    # it drops the WHOLE file (parse_failed), measured against LoadDir.
    # These used to end both readers with AttributeError / TypeError.
    _WRONG_TYPE = {
        "defaults-not-a-mapping": (
            "_defaults.yaml", "defaults: [1, 2]\n",
            "'defaults' must be a mapping, got list", 70, 60),
        "optional-overrides-not-a-list": (
            "_defaults.yaml",
            "defaults:\n  mysql_connections: 80\noptional_overrides: 5\n",
            "'optional_overrides' must be a list, got int", 70, 60),
        "profile-body-not-a-mapping": (
            "_profiles.yaml", "profiles:\n  gold: [1, 2]\n",
            "'profiles.gold' must be a mapping, got list", 70, None),
        # Another profile's body: the file still goes, gold with it.
        "sibling-profile-body-not-a-mapping": (
            "_profiles.yaml",
            "profiles:\n  gold:\n    mysql_slow_queries: 60\n  bad: [1, 2]\n",
            "'profiles.bad' must be a mapping, got list", 70, None),
        "optional-overrides-entry-a-mapping": (
            "_defaults.yaml",
            "defaults:\n  mysql_connections: 80\noptional_overrides: [{a: 1}]\n",
            "'optional_overrides' entries must be scalars, got dict", 70, 60),
        "optional-overrides-entry-a-list": (
            "_defaults.yaml",
            "defaults:\n  mysql_connections: 80\noptional_overrides: [[a]]\n",
            "'optional_overrides' entries must be scalars, got list", 70, 60),
        # `!!set` is a mapping node to the exporter (and to diagnose's
        # loaders): where a string entry is wanted, the file fails like
        # `[{a: 1}]`.
        "optional-overrides-entry-a-set": (
            "_defaults.yaml",
            "defaults:\n  mysql_connections: 80\noptional_overrides: [!!set {a}]\n",
            "'optional_overrides' entries must be scalars, got dict", 70, 60),
        "optional-overrides-entry-an-empty-set": (
            "_defaults.yaml",
            "defaults:\n  mysql_connections: 80\noptional_overrides: [!!set {}]\n",
            "'optional_overrides' entries must be scalars, got dict", 70, 60),
        "optional-overrides-entry-a-set-in-profiles-file": (
            "_profiles.yaml",
            "profiles:\n  gold:\n    mysql_slow_queries: 60\n"
            "optional_overrides: [!!set {a}]\n",
            "'optional_overrides' entries must be scalars, got dict", 70, None),
    }

    # The other side of the line: each of these LOADS on the exporter
    # (parse_failed empty; the values are what /metrics serves, measured
    # against LoadDir), so nothing may be skipped.
    _NULL_IS_FINE = {
        "profile-body-null": (
            "_profiles.yaml", "profiles:\n  gold: ~\n", {
                "mysql_connections": 70, "mysql_slow_queries": 90}),
        "sibling-profile-body-null": (
            "_profiles.yaml",
            "profiles:\n  gold:\n    mysql_slow_queries: 60\n  bad: ~\n", {
                "mysql_connections": 70, "mysql_slow_queries": 60}),
        "optional-overrides-null": (
            "_defaults.yaml",
            "defaults:\n  mysql_connections: 80\n  mysql_slow_queries: 90\n"
            "optional_overrides: ~\n", {
                "mysql_connections": 70, "mysql_slow_queries": 60}),
        "optional-overrides-scalar-entries": (
            "_defaults.yaml",
            "defaults:\n  mysql_connections: 80\n  mysql_slow_queries: 90\n"
            "optional_overrides: [1, ~, true, x]\n", {
                "mysql_connections": 70, "mysql_slow_queries": 60}),
        # /metrics serves no row without a platform default, so there is no
        # value to compare here — only that the file is not dropped.
        "defaults-null": ("_defaults.yaml", "defaults: ~\n", None),
    }

    # `!!set` was read here as a mapping (the exporter decoded it by its
    # kind). Since ADR-203 step 6 (#3206) `da-guard parse-tree` refuses the
    # tag (tag_not_allowed) and the exporter drops the file whole, so neither
    # reader answers. (file, body)
    _SET_IS_REFUSED = {
        "defaults-a-set": (
            "_defaults.yaml", "defaults: !!set {mysql_connections, mysql_slow_queries}\n"),
        "profiles-a-set": ("_profiles.yaml", "profiles: !!set {gold}\n"),
        "profile-body-a-set": (
            "_profiles.yaml", "profiles:\n  gold: !!set {mysql_slow_queries}\n"),
        "sibling-profile-body-a-set": (
            "_profiles.yaml",
            "profiles:\n  gold:\n    mysql_slow_queries: 60\n  bad: !!set {k}\n"),
    }

    @pytest.mark.parametrize("case", sorted(_SET_IS_REFUSED))
    def test_a_set_fails_closed(self, tmp_path, case):
        fname, body = self._SET_IS_REFUSED[case]
        files = {
            "_defaults.yaml":
                "defaults:\n  mysql_connections: 80\n  mysql_slow_queries: 90\n",
            "tx.yaml": "tenants:\n  tx:\n    _profile: gold\n"
                       "    mysql_connections: 70\n",
            "_profiles.yaml": "profiles:\n  gold:\n    mysql_slow_queries: 60\n",
        }
        files[fname] = body
        for name, text in files.items():
            (tmp_path / name).write_text(text, encoding="utf-8")
        with refuses(fname):
            diagnose.lookup_tenant_profile("tx", str(tmp_path))

    @pytest.mark.parametrize("case", sorted(_NULL_IS_FINE))
    def test_a_null_value_is_not_a_wrong_type(self, tmp_path, capsys, case):
        fname, body, resolved = self._NULL_IS_FINE[case]
        files = {
            "_defaults.yaml":
                "defaults:\n  mysql_connections: 80\n  mysql_slow_queries: 90\n",
            "tx.yaml": "tenants:\n  tx:\n    _profile: gold\n"
                       "    mysql_connections: 70\n",
            "_profiles.yaml": "profiles:\n  gold:\n    mysql_slow_queries: 60\n",
        }
        files[fname] = body
        for name, text in files.items():
            (tmp_path / name).write_text(text, encoding="utf-8")
        d = str(tmp_path)
        assert diagnose.lookup_tenant_profile("tx", d) == "gold"
        chain = diagnose.resolve_inheritance_chain("tx", d)
        assert "skipped_unusable_files" not in chain
        if resolved is not None:
            assert _own(chain)["resolved"] == resolved  # #3832: the tree's own
        result = self._check(d)
        assert "skipped_unusable_files" not in result["inheritance_chain"]
        _assert_only_unread_declared_warns(
            capsys.readouterr().err, fname == "_defaults.yaml" and "!!set" in body)

    @pytest.mark.parametrize("case", sorted(_WRONG_TYPE))
    def test_a_wrong_type_value_fails_closed(self, tmp_path, case):
        """#2526: was a WARN and a chain without that file; the exporter
        drops the file, so neither reader answers."""
        fname, body, _reason, _conn, _slow = self._WRONG_TYPE[case]
        files = {
            "_defaults.yaml": "defaults:\n  mysql_connections: 80\n",
            "tx.yaml": "tenants:\n  tx:\n    _profile: gold\n"
                       "    mysql_connections: 70\n",
            "_profiles.yaml": "profiles:\n  gold:\n    mysql_slow_queries: 60\n",
        }
        files[fname] = body
        for name, text in files.items():
            (tmp_path / name).write_text(text, encoding="utf-8")
        d = str(tmp_path)
        with refuses(fname):
            diagnose.lookup_tenant_profile("tx", d)
        with refuses(fname):
            self._check(d)

    def test_a_platform_file_dropped_for_its_type_fails_closed(self, tmp_path):
        """The exporter drops the whole file, `tenants:` entry and all."""
        (tmp_path / "_defaults.yaml").write_text(
            "defaults:\n  mysql_connections: 80\n", encoding="utf-8")
        (tmp_path / "_platform.yaml").write_text(
            "optional_overrides: 5\ntenants:\n  tx:\n    _profile: gold\n",
            encoding="utf-8")
        (tmp_path / "tx.yaml").write_text(
            "tenants:\n  tx:\n    mysql_connections: 70\n", encoding="utf-8")
        with refuses("_platform.yaml"):
            diagnose.lookup_tenant_profile("tx", str(tmp_path))


def _assert_only_unread_declared_warns(err: str, root_set: bool) -> None:
    """No WARN — except, for a root `_defaults.yaml` that holds a `!!set`, the
    one naming why `optional_overrides` was not read: the exporter decodes the
    set by its kind, `da-guard parse-tree` refuses the tag (ADR-203 §2), and
    `declared` is read through parse-tree (#2906) — so it is left empty and
    said so, never guessed."""
    warns = [line for line in err.splitlines() if "WARN" in line]
    if not root_set:
        assert warns == []
        return
    assert warns and all(
        line.strip() == "WARN: _defaults.yaml: optional_overrides not read "
                        "(declared left empty): tag_not_allowed" for line in warns), err


class TestSetTagReadAsTheExporterReadsIt:
    """#1522: yaml.v3 decodes a `!!set`-tagged node by its kind, so in a
    mapping position it is that mapping, values kept. PyYAML's own `!!set`
    builds a Python set and drops the values; diagnose's loaders do not.

    Each case is written twice — with `!!set` and as the plain mapping
    (the control, which must already give the right answer) — and both
    must resolve to what /metrics serves (measured against LoadDir +
    ResolveAt on the same tree)."""

    _DEFAULTS = "defaults:\n  mysql_connections: 80\n  mysql_slow_queries: 90\n"
    _TX = "tenants:\n  tx:\n    _profile: gold\n    mysql_connections: 70\n"
    _PROF = "profiles:\n  gold:\n    mysql_slow_queries: 60\n"

    # case: (files with {TAG} where the set/plain tag goes, profile, /metrics)
    _CASES = {
        "profile-body-flow": (
            {"_profiles.yaml": "profiles:\n  gold: {TAG}{mysql_slow_queries: 55}\n"},
            "gold", {"mysql_connections": 70, "mysql_slow_queries": 55}),
        "profile-body-block": (
            {"_profiles.yaml": "profiles:\n  gold: {TAG}\n    mysql_slow_queries: 55\n"},
            "gold", {"mysql_connections": 70, "mysql_slow_queries": 55}),
        "profiles": (
            {"_profiles.yaml": "profiles: {TAG}{gold: {mysql_slow_queries: 55}}\n"},
            "gold", {"mysql_connections": 70, "mysql_slow_queries": 55}),
        "defaults": (
            {"_defaults.yaml":
                "defaults: {TAG}{mysql_connections: 5, mysql_slow_queries: 6}\n",
             "tx.yaml": "tenants:\n  tx:\n    mysql_connections: 70\n",
             "_profiles.yaml": None},
            None, {"mysql_connections": 70, "mysql_slow_queries": 6}),
        "tenant-block": (
            {"tx.yaml": "tenants: {tx: {TAG}{mysql_connections: 71, "
                        "_profile: gold}}\n"},
            "gold", {"mysql_connections": 71, "mysql_slow_queries": 60}),
    }

    def _tree(self, tmp_path, overrides, tag):
        files = {"_defaults.yaml": self._DEFAULTS, "tx.yaml": self._TX,
                 "_profiles.yaml": self._PROF}
        files.update(overrides)
        for name, text in files.items():
            if text is not None:
                (tmp_path / name).write_text(text.replace("{TAG}", tag),
                                             encoding="utf-8")
        return str(tmp_path)

    @pytest.mark.parametrize("case", sorted(_CASES))
    def test_a_plain_mapping_resolves_as_metrics_serves(self, tmp_path, capsys, case):
        overrides, profile, served = self._CASES[case]
        d = self._tree(tmp_path, overrides, "")
        chain = diagnose.resolve_inheritance_chain("tx", d)
        assert "skipped_unusable_files" not in chain
        assert chain["profile_name"] == profile
        assert _own(chain)["resolved"] == served  # #3832: the tree's own
        assert diagnose.lookup_tenant_profile("tx", d) == profile
        _assert_only_unread_declared_warns(capsys.readouterr().err, False)

    @pytest.mark.parametrize("case", sorted(_CASES))
    def test_a_set_in_a_mapping_position_fails_closed(self, tmp_path, case):
        """Since ADR-203 step 6 (#3206) `da-guard parse-tree` refuses `!!set`
        (tag_not_allowed) and the exporter drops the file holding it; it
        used to read the set as its mapping, values kept (#1522)."""
        overrides, _profile, _served = self._CASES[case]
        d = self._tree(tmp_path, overrides, "!!set ")
        fname = next(n for n, t in overrides.items() if t is not None and "{TAG}" in t)
        with refuses(fname):
            diagnose.resolve_inheritance_chain("tx", d)

    def test_a_tenants_set_fails_closed(self, tmp_path):
        """`tenants: !!set {tx}` was `tenants: {tx: ~}` on /metrics; since
        ADR-203 step 6 (#3206) the exporter drops the file."""
        d = self._tree(tmp_path, {"tx.yaml": "tenants: !!set {tx}\n"}, "")
        with refuses("tx.yaml"):
            diagnose.resolve_inheritance_chain("tx", d)

    def test_a_repeated_key_in_a_set_fails_closed(self, tmp_path):
        d = self._tree(tmp_path, {
            "_profiles.yaml":
                "profiles:\n  gold: !!set {mysql_slow_queries: 55, "
                "mysql_slow_queries: 56}\n"}, "")
        with refuses("_profiles.yaml"):
            diagnose.resolve_inheritance_chain("tx", d)

    @pytest.mark.parametrize("body", [
        "defaults: {1: 5, mysql_connections: 80}\n"], ids=["plain"])
    def test_a_non_string_defaults_key_does_not_end_the_run(
            self, tmp_path, capsys, body):
        """/effective keys it by its text, `"1"` (#2547); must not raise."""
        d = self._tree(tmp_path, {
            "_defaults.yaml": body,
            "tx.yaml": "tenants:\n  tx:\n    mysql_connections: 70\n",
            "_profiles.yaml": None}, "")
        chain = diagnose.resolve_inheritance_chain("tx", d)
        # (`!!set` was a row here; refused since ADR-203 step 6, #3206)
        assert chain["resolved"]["mysql_connections"] == 70
        assert 1 not in chain["resolved"]
        with mock.patch.object(diagnose, "tenant_expected_kind",
                               return_value=(None, None)), \
                mock.patch.object(diagnose, "query_prometheus",
                                  return_value=([], None)):
            result = diagnose.check("tx", "http://prom:9090", config_dir=d)
        assert result["status"] == "unchecked"


class TestRound1ReviewPins:
    """#2526 blind review round 1: each pins one behaviour a mutant left
    green."""

    @staticmethod
    def _tree(tmp_path, files):
        for rel, body in files.items():
            (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / rel).write_text(body, encoding="utf-8")
        return str(tmp_path)

    def test_defaults_layers_are_listed_root_first(self, tmp_path):
        """Ordered by `defaults_chain` level, not by file name: `A/` sorts
        before `_` (0x41 < 0x5F), so a name sort would put it first."""
        d = self._tree(tmp_path, {
            "_defaults.yaml": "defaults:\n  cpu: 50\n  mem: 60\n",
            "A/_defaults.yaml": "defaults:\n  cpu: 51\n",
            "A/ta.yaml": "tenants:\n  ta:\n    x: 1\n"})
        chain = _own(diagnose.resolve_inheritance_chain("ta", d))  # #3832
        assert [c["source"] for c in chain["chain"]] == [
            "_defaults.yaml", "A/_defaults.yaml", "A/ta.yaml"]

    def test_a_served_whole_number_is_printed_as_go_wrote_it(self, tmp_path):
        d = self._tree(tmp_path, {"_defaults.yaml": "defaults:\n  cpu: 50\n",
                                  "ta.yaml": "tenants:\n  ta:\n    cpu: 70\n"})
        p = subprocess.run([sys.executable, diagnose.__file__, "ta", "--config-dir", d,
                            "--show-inheritance"], capture_output=True, text=True,
                           encoding="utf-8", timeout=120)
        assert p.returncode == 0, p.stderr
        assert '"cpu": 70' in p.stdout and "70.0" not in p.stdout, p.stdout
        assert type(json.loads(p.stdout)["resolved"]["cpu"]) is int

    def test_unserved_keys_keep_the_value_effective_decodes(self, tmp_path):
        """No /metrics row: /effective's value (1, not served-values' text '1')."""
        d = self._tree(tmp_path, {"_defaults.yaml": "defaults:\n  cpu: 50\n",
                                  "ta.yaml": "tenants:\n  ta:\n    x: 1\n    cpu: disable\n"})
        assert _own(diagnose.resolve_inheritance_chain("ta", d))["resolved"] == {
            "cpu": "disable", "x": 1}  # #3832: the tree's own

    def test_effective_warnings_are_printed(self, tmp_path, capsys, monkeypatch):
        """Go fills no `warnings` today; when it does, they reach stderr."""
        d = self._tree(tmp_path, {"_defaults.yaml": "defaults:\n  cpu: 50\n",
                                  "ta.yaml": "tenants:\n  ta: {}\n"})
        real = diagnose.load_effective_tree

        def with_warning(base):
            tree = real(base)
            te = tree.tenants["ta"]
            return tree._replace(tenants={"ta": te._replace(warnings=["two carriers here"])})

        monkeypatch.setattr(diagnose, "load_effective_tree", with_warning)
        diagnose.resolve_inheritance_chain("ta", d)
        assert "WARN: two carriers here" in capsys.readouterr().err

    def test_a_tenant_served_values_lacks_fails_closed(self, tmp_path, monkeypatch):
        d = self._tree(tmp_path, {"_defaults.yaml": "defaults:\n  cpu: 50\n",
                                  "ta.yaml": "tenants:\n  ta: {}\n"})
        real = diagnose.load_served_tree
        monkeypatch.setattr(diagnose, "load_served_tree",
                            lambda base: real(base)._replace(tenants={}))
        with pytest.raises(ServedValuesError, match="no tenant 'ta'"):
            diagnose.resolve_inheritance_chain("ta", d)

    def test_a_nested_tree_gets_no_flat_read_warning(self, tmp_path, capsys):
        """`declared` comes from the root entry of /effective's defaults
        chain, not from a Python carrier lookup that warned "read FLAT"."""
        d = self._tree(tmp_path, {
            "_defaults.yaml": "defaults:\n  cpu: 50\noptional_overrides: [extra_key]\n",
            "team/_defaults.yaml": "defaults:\n  cpu: 51\n",
            "team/ta.yaml": "tenants:\n  ta: {}\n"})
        chain = diagnose.resolve_inheritance_chain("ta", d)
        assert chain["declared"] == ["extra_key", *sorted(BUILTIN_OFF)]  # #4163
        err = capsys.readouterr().err
        assert "FLAT" not in err and "SKIPPED" not in err, err


# ---------------------------------------------------------------------------
# #1524: a given --config-dir is a question, never a no-op
# ---------------------------------------------------------------------------

class TestGivenConfigDirIsNeverSilent:
    """#1524: `--config-dir` given but unusable (not there, not a directory,
    '') or naming a tree without the tenant used to exit 0 — printing
    `{"error": "Could not resolve inheritance chain"}` under
    `--show-inheritance`, and answering `check()` as if no `--config-dir`
    had been given. Each is now rc 2 with a reason; the good tree is the
    must-fire control that the refusals are not just "rc 2 for everything"."""

    @staticmethod
    def _tree(tmp_path):
        (tmp_path / "_defaults.yaml").write_text("defaults:\n  cpu: 50\n  mem: 60\n",
                                                 encoding="utf-8")
        (tmp_path / "db-a.yaml").write_text("tenants:\n  db-a:\n    cpu: 90\n",
                                            encoding="utf-8")
        return str(tmp_path)

    @staticmethod
    def _cli(*argv):
        p = subprocess.run([sys.executable, diagnose.__file__, *argv, "--json"],
                           capture_output=True, text=True, encoding="utf-8", timeout=120)
        # #3558: a document on stdout only with rc 0/1; a caller error has none
        return p, (json.loads(p.stdout) if p.returncode in (0, 1) else None)

    @pytest.mark.parametrize("case", ["missing", "plain-file", "empty"])
    def test_an_unusable_dir_exits_2_naming_it(self, tmp_path, case):
        target = {"missing": str(tmp_path / "nope"),
                  "plain-file": str(tmp_path / "f.yaml"),
                  "empty": ""}[case]
        (tmp_path / "f.yaml").write_text("tenants: {}\n", encoding="utf-8")
        p, doc = self._cli("db-a", "--config-dir", target, "--show-inheritance")
        assert p.returncode == 2, (p.stdout, p.stderr)
        assert doc is None and p.stdout == "", p.stdout
        assert "--config-dir" in p.stderr, p.stderr
        assert "Could not resolve" not in p.stdout

    def test_a_tree_without_the_tenant_exits_2(self, tmp_path):
        p, doc = self._cli("db-z", "--config-dir", self._tree(tmp_path), "--show-inheritance")
        assert p.returncode == 2, (p.stdout, p.stderr)
        assert doc is None and p.stdout == "", p.stdout
        assert "no tenant 'db-z'" in p.stderr, p.stderr

    def test_must_fire_control_the_good_tree_still_answers(self, tmp_path):
        p, doc = self._cli("db-a", "--config-dir", self._tree(tmp_path), "--show-inheritance")
        assert p.returncode == 0, p.stderr
        own = _own(doc)  # #3832: the tree's own layers
        assert [c["layer"] for c in own["chain"]] == ["defaults", "tenant"], doc
        assert own["resolved"] == {"cpu": 90, "mem": 60}, doc

    def test_the_cli_refuses_before_any_cluster_query(self, tmp_path, monkeypatch):
        """Without `--show-inheritance`: refused before `check()` queries
        anything (the chain would raise too, but only after up to four
        Prometheus queries and a kubectl call)."""
        asked = []
        monkeypatch.setattr(diagnose, "tenant_expected_kind",
                            lambda *a: asked.append(a) or (None, None))
        monkeypatch.setattr(diagnose, "query_prometheus",
                            lambda *a: asked.append(a) or ([], None))
        monkeypatch.setattr(sys, "argv", ["diagnose", "db-a", "--config-dir",
                                          str(tmp_path / "nope")])
        with pytest.raises(diagnose.CallerError) as exc:
            diagnose.main()
        assert exc.value.reason == "dir_not_found"
        assert asked == []

    @pytest.mark.parametrize("case", ["missing", "empty", "no-tenant"])
    def test_check_does_not_answer_as_if_no_dir_was_given(self, tmp_path, monkeypatch, case):
        """`check()` (batch-diagnose imports it) used to skip the chain for
        '' and answer without it for the other two. An unusable path is
        refused before any query, as on the CLI."""
        asked = []
        monkeypatch.setattr(diagnose, "tenant_expected_kind",
                            lambda *a: asked.append(a) or (None, None))
        monkeypatch.setattr(diagnose, "query_prometheus",
                            lambda *a: asked.append(a) or ([], None))
        target = {"missing": str(tmp_path / "nope"), "empty": "",
                  "no-tenant": self._tree(tmp_path)}[case]
        want = diagnose.TenantNotFoundError if case == "no-tenant" else diagnose.CallerError
        with pytest.raises(want):
            diagnose.check("db-z", "http://prom", config_dir=target)
        assert (asked == []) is (case != "no-tenant"), asked
        # must-fire control: the same check with the tenant the tree has
        if case == "no-tenant":
            doc = diagnose.check("db-a", "http://prom", config_dir=target)
            assert "inheritance_chain" in doc, doc

    def test_check_takes_a_chain_or_a_dir_not_both(self, tmp_path):
        """#1525: batch-diagnose hands check() a chain it resolved once."""
        with pytest.raises(TypeError):
            diagnose.check("db-a", "http://prom", config_dir=self._tree(tmp_path),
                           chain={})


# ── 重構 W2：tenant 進 PromQL 前跳脫 label 值 ─────────────────────────
class TestTenantIsEscapedInPromql:
    """以前 tenant 原樣插進 `tenant="…"`：含 `"` 或 `\\` 的值會改寫 selector
    （`x",tenant=~".+` 讓查詢涵蓋所有租戶）。"""

    TENANT = 'x",tenant=~".+\\'
    ESCAPED = 'tenant="x\\",tenant=~\\".+\\\\"'

    def _capture(self, monkeypatch):
        sent = []

        def fake(url, promql):
            sent.append(promql)
            return [], None
        monkeypatch.setattr(diagnose, "query_prometheus", fake)
        return sent

    def test_every_query_of_a_check_carries_the_escaped_value(self, monkeypatch):
        sent = self._capture(monkeypatch)
        monkeypatch.setattr(diagnose, "pod_phase", lambda t, ns=None: "Running")
        monkeypatch.setattr(diagnose, "tenant_expected_kind",
                            lambda t, u, d=None: (diagnose.MARIADB_KIND, None))
        diagnose._check(self.TENANT, "http://prom:9090", base=None, chain=None)
        assert len(sent) >= 3, sent
        for q in sent:
            assert self.ESCAPED in q, q

    def test_the_expected_exporter_query(self, monkeypatch):
        sent = self._capture(monkeypatch)
        diagnose.tenant_expected_kind(self.TENANT, "http://prom:9090")
        assert sent == ["tenant_expected_exporter{" + self.ESCAPED + "}"], sent
