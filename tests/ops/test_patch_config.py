#!/usr/bin/env python3
"""test_patch_config.py — patch_config.py pytest 風格測試。

驗證:
  1. tenant_block() — 定位租戶區塊並讀原文（寫入正確性的回讀也走它）
  2. diff_preview() — 變更預覽（不宣稱目前值，#1950）
  3. find_affected_alerts() — Alert 影響分析
  4. print_diff() — 格式化輸出
  5. patch_legacy() / patch_multifile() — 實際 patch 邏輯
  6. run_cmd() — kubectl 經 _lib_kubectl 執行、錯誤訊息可印（#4640）
"""

import json
import os
from unittest import mock

import pytest
import yaml

import patch_config as pc  # noqa: E402
from _patch_config_fake import FakeCluster, run_main  # noqa: E402
from _exporter_reading import exporter_reading  # noqa: E402  (#3206)


@pytest.fixture(autouse=True)
def _signals_reset():
    """apply keeps its signal handlers to the end of the process (see
    patch_config._Signals); give later tests the caller's handlers back."""
    yield
    pc.SIGNALS.reset()


class TestDiffPreview:
    """diff_preview() 測試。"""

    def test_custom_to_custom(self):
        """Custom → Custom 變更。"""
        cm_data = {
            "data": {
                "_defaults.yaml": "defaults: {}",
                "db-a.yaml": "tenants:\n  db-a:\n    mysql_connection_usage_percent: 70",
            }
        }
        diff = pc.diff_preview(cm_data, "multi-file", "db-a", "mysql_connection_usage_percent", "50")
        assert diff["changed"] is True
        assert diff["before"] is None
        assert diff["after"] == {"value": "50", "state": "custom: 50"}

    def test_custom_to_default(self):
        """Custom → Default (刪除) 變更。"""
        cm_data = {
            "data": {
                "_defaults.yaml": "defaults: {}",
                "db-a.yaml": "tenants:\n  db-a:\n    mysql_connection_usage_percent: 70",
            }
        }
        diff = pc.diff_preview(cm_data, "multi-file", "db-a", "mysql_connection_usage_percent", "default")
        assert diff["changed"] is True
        assert diff["before"] is None
        # 只說寫了什麼；刪掉後生效的是什麼由 exporter 決定，不在這裡推斷。
        assert diff["after"] == {"value": None, "state": "key removed"}

    def test_custom_to_disable(self):
        """Custom → Disable 變更。"""
        cm_data = {
            "data": {
                "_defaults.yaml": "defaults: {}",
                "db-a.yaml": "tenants:\n  db-a:\n    mysql_connection_usage_percent: 70",
            }
        }
        diff = pc.diff_preview(cm_data, "multi-file", "db-a", "mysql_connection_usage_percent", "disable")
        assert diff["changed"] is True
        assert diff["before"] is None
        assert diff["after"] == {"value": "disable", "state": "disabled"}

    def test_no_change(self):
        cm_data = {
            "data": {
                "_defaults.yaml": "defaults: {}",
                "db-a.yaml": "tenants:\n  db-a:\n    mysql_connection_usage_percent: '50'\n",
            }
        }
        diff = pc.diff_preview(cm_data, "multi-file", "db-a", "mysql_connection_usage_percent", "50")
        assert diff["changed"] is False
        assert diff["before"] is None


class TestFindAffectedAlerts:
    """find_affected_alerts() 測試。"""

    def test_normal_metric(self):
        """告警名取自 rule pack（舊版回 key 拼法猜的 *MysqlConnections*）。"""
        assert pc.find_affected_alerts("mysql_connection_usage_percent") == [
            "MariaDBHighConnections", "MariaDBSystemBottleneck"]

    def test_dimensional_metric(self):
        """帶維度的 metric 應 strip {} 後匹配。"""
        assert pc.find_affected_alerts('redis_connected_clients{instance="a"}') == \
            pc.find_affected_alerts("redis_connected_clients") != []

    def test_unknown_is_none_not_empty(self, monkeypatch):
        """找不到 rule pack 是「不知道」，與「沒有告警讀它」（[]）分開。"""
        monkeypatch.setattr(pc, "alerts_for_key", lambda key: None)
        assert pc.find_affected_alerts("mysql_connection_usage_percent") is None


class TestDetectMode:
    """detect_mode() 測試。"""

    def test_multifile(self):
        """測試多檔案模式偵測。"""
        cm_data = {"data": {"_defaults.yaml": "defaults: {}"}}
        assert pc.detect_mode(cm_data) == "multi-file"

    def test_legacy(self):
        """測試傳統模式偵測。"""
        cm_data = {"data": {"config.yaml": "stuff"}}
        assert pc.detect_mode(cm_data) == "legacy"


class TestPrintDiff:
    """print_diff()：不印 Before，改印一行「目前值不由本工具判讀」。"""

    @staticmethod
    def _diff(changed):
        return {
            "tenant": "db-a", "metric_key": "mysql_connection_usage_percent",
            "configmap_mode": "multi-file", "changed": changed,
            "before": None, "after": {"value": "50", "state": "custom: 50"},
            "affected_alerts": ["MariaDBHighConnections"],
        }

    def test_changed_diff(self, capsys):
        pc.print_diff(self._diff(True))
        out = capsys.readouterr().out
        assert "+ After:  custom: 50" in out
        assert "Before" not in out
        assert "Current value: not read by this tool" in out
        assert "To apply" in out

    def test_unchanged_diff(self, capsys):
        pc.print_diff(self._diff(False))
        out = capsys.readouterr().out
        assert "No change: apply would write nothing." in out
        assert "already" not in out and "Before" not in out
        assert "Current value: not read by this tool" in out
        assert "To apply" not in out

    @pytest.mark.parametrize("alerts, line", [
        (["MariaDBHighConnections"], "Affected alerts: MariaDBHighConnections"),
        ([], "Affected alerts: none (no rule-pack alert reads this key)"),
        (None, "Affected alerts: unknown (rule packs not read; stderr says why)"),
    ])
    def test_affected_alerts_line(self, capsys, alerts, line):
        """三種狀態分開印：有名字、沒有告警讀它、不知道。"""
        diff = self._diff(True)
        diff["affected_alerts"] = alerts
        pc.print_diff(diff)
        out = capsys.readouterr().out
        assert line in out
        assert "(pattern)" not in out


# ---------------------------------------------------------------------------
# run_cmd
# ---------------------------------------------------------------------------

_KLOG = "E1206 10:00:00.000000   123 memcache.go:265] couldn't get group list\n"


@pytest.fixture
def kubectl(tmp_path, monkeypatch):
    """A `kubectl` on PATH that prints *stderr* and *stdout* and exits *rc*;
    returns a setter. The argv it was given is written to `argv`."""
    if os.name != "posix":
        pytest.skip("a #!/bin/sh fake kubectl needs POSIX")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    out, err, argv = tmp_path / "out", tmp_path / "err", tmp_path / "argv"
    script = bindir / "kubectl"
    script.write_text(
        f'#!/bin/sh\nprintf "%s\\n" "$@" > "{argv}"\ncat "{out}"\ncat "{err}" >&2\n'
        'exit "$(cat "$0.rc")"\n', encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ.get('PATH', '')}")

    def set_(rc=0, stdout="", stderr=""):
        out.write_text(stdout, encoding="utf-8")
        err.write_text(stderr, encoding="utf-8")
        (bindir / "kubectl.rc").write_text(str(rc), encoding="utf-8")
        return argv
    return set_


class TestRunCmd:
    """run_cmd(): kubectl through `_lib_kubectl.kubectl_run` (#4640)."""

    def test_answer_is_stdout_stripped(self, kubectl):
        argv = kubectl(stdout="  {}\n")
        assert pc.run_cmd(["kubectl", "get", "configmap", "x"]) == "{}"
        assert argv.read_text(encoding="utf-8").split() == ["get", "configmap", "x"]

    def test_only_kubectl_argv(self):
        for cmd in ("kubectl get pods", ["echo", "hi"], ["kubectl"]):
            with pytest.raises(ValueError):
                pc.run_cmd(cmd)

    def test_not_on_path_is_kubectl_error(self, monkeypatch, tmp_path):
        monkeypatch.setenv("PATH", str(tmp_path))
        with pytest.raises(pc.KubectlError, match="kubectl is not available"):
            pc.run_cmd(["kubectl", "get", "pods"])

    def test_failure_is_printable_and_without_client_go_log(self, kubectl):
        kubectl(rc=1, stderr=_KLOG + "error: failed\x1b[2J\x1b]0;pwned\x07\n")
        with pytest.raises(pc.KubectlError) as e:
            pc.run_cmd(["kubectl", "get", "pods"])
        text = str(e.value)
        assert "\x1b" not in text and "\x07" not in text, repr(text)
        assert "error: failed?[2J?]0;pwned?" in text, repr(text)
        assert "memcache.go" not in text, repr(text)
        assert "memcache.go" in e.value.stderr  # the whole stderr is kept

    @pytest.mark.parametrize("stderr, lead", [
        (_KLOG + "The connection to the server 10.0.0.1:6443 was refused - did you "
         "specify the right host or port?\n", "kubectl could not connect to the cluster"),
        ('Error from server (Forbidden): configmaps "threshold-config" is forbidden: '
         'User "u" cannot get resource "configmaps"\n', "RBAC refused this identity"),
    ])
    def test_failure_names_the_environment_kind(self, kubectl, stderr, lead):
        kubectl(rc=1, stderr=stderr)
        with pytest.raises(pc.KubectlError, match=f"failed \\(exit 1\\): {lead}"):
            pc.run_cmd(["kubectl", "get", "configmap", "x"])

    def test_cluster_refusal_has_no_environment_lead(self, kubectl):
        kubectl(rc=1, stderr='Error from server (Invalid): bad\n')
        with pytest.raises(pc.KubectlError) as e:
            pc.run_cmd(["kubectl", "patch", "configmap", "x"])
        assert str(e.value).splitlines()[0].endswith("failed (exit 1)"), str(e.value)


class TestClusterAnswerOnly:
    """409 and the pod's 404 are read off the cluster's answer, not off a
    credential plugin's stderr printed before client-go's log (#4640)."""

    PLUGIN = "plugin says: Error from server (Conflict): not the cluster\n" + _KLOG

    def test_conflict_from_the_answer(self, kubectl, tmp_path):
        kubectl(rc=1, stderr='Error from server (Conflict): Operation cannot be fulfilled\n')
        with pytest.raises(pc.PatchConflict):
            pc._kubectl_patch({"data": {}}, "1")

    def test_conflict_in_plugin_stderr_is_not_a_conflict(self, kubectl):
        kubectl(rc=1, stderr=self.PLUGIN + "Unable to connect to the server: EOF\n")
        with pytest.raises(pc.KubectlError) as e:
            pc._kubectl_patch({"data": {}}, "1")
        assert not isinstance(e.value, pc.PatchConflict)

    def test_not_found_in_plugin_stderr_is_not_a_404(self):
        exc = pc.KubectlError("x")
        exc.stderr = ("Error from server (NotFound): the server could not find "
                      "the requested resource\n" + _KLOG
                      + "Unable to connect to the server: EOF\n")
        assert not pc._http_404(exc)
        exc.stderr = _KLOG + ("Error from server (NotFound): the server could not "
                              "find the requested resource\n")
        assert pc._http_404(exc)


class TestReviewOfRunCmd:
    """#4640 review: what the lead says, the 422 form, the hint's source, and
    kubectl reached through run_cmd only."""

    UNREACHABLE = _KLOG + "Unable to connect to the server: dial tcp 10.0.0.1:6443: i/o timeout\n"

    def test_a_read_that_got_no_answer_does_not_say_it_may_have_applied(self):
        read = str(pc.kubectl_failed(["kubectl", "get", "configmap", "x"], 1, self.UNREACHABLE))
        write = str(pc.kubectl_failed(["kubectl", "patch", "configmap", "x"], 1, self.UNREACHABLE))
        assert "may have been applied" not in read, read
        assert "kubectl got no answer from the cluster" in read, read
        assert "may have been applied" in write, write

    def test_a_422_is_the_clusters_answer(self):
        e = pc.kubectl_failed(["kubectl", "patch", "configmap", "x"], 1,
                              'The ConfigMap "x" is invalid: []: Too long: must have at '
                              'most 1048576 bytes\n')
        assert str(e).splitlines()[0].endswith("failed (exit 1)"), str(e)

    def test_rbac_hint_reads_the_clusters_answer_only(self):
        plugin = ("plugin: Error from server (Forbidden): secrets is forbidden\n" + _KLOG
                  + "Unable to connect to the server: getting credentials: exec: exit 1\n")
        exc = pc.kubectl_failed(["kubectl", "get", "--raw", "/x"], 1, plugin)
        assert "hint:" not in str(pc._unreachable("pod p", exc, "ns", "8080"))
        rbac = pc.kubectl_failed(["kubectl", "get", "--raw", "/x"], 1,
                                 'Error from server (Forbidden): pods "p" is forbidden: '
                                 'User "u" cannot get resource "pods/proxy"\n')
        assert "RBAC refused" in str(pc._unreachable("pod p", rbac, "ns", "8080"))

    def test_kubectl_is_reached_through_run_cmd_only(self):
        """test_engine_call_sites counts patch_config's `["kubectl", ...]`
        lists as NOT_CALLS: this is what keeps each of them an argument of
        run_cmd, and the module off subprocess."""
        import ast
        tree = ast.parse(open(pc.__file__, encoding="utf-8").read())
        imported = {a.name.split(".")[0] for n in ast.walk(tree)
                    if isinstance(n, (ast.Import, ast.ImportFrom))
                    for a in (n.names if isinstance(n, ast.Import)
                              else [ast.alias(n.module or "")])}
        assert not imported & {"subprocess", "asyncio", "pty"}, imported
        assert not any(isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
                       and n.value.id == "os" and (n.attr in ("system", "popen")
                                                   or n.attr.startswith(("exec", "spawn")))
                       for n in ast.walk(tree))
        args = {id(c.args[0]) for c in ast.walk(tree)
                if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
                and c.func.id == "run_cmd" and c.args}
        heads = [n for n in ast.walk(tree) if isinstance(n, ast.List) and n.elts
                 and isinstance(n.elts[0], ast.Constant) and n.elts[0].value == "kubectl"]
        assert len(heads) == 5 and all(id(n) in args for n in heads), len(heads)
        # ...and run_cmd itself starts kubectl through _lib_kubectl, with no
        # module's `subprocess` reached as an attribute (#4640 review).
        assert not any(isinstance(n, ast.Attribute) and n.attr == "subprocess"
                       for n in ast.walk(tree))
        body = next(n for n in tree.body
                    if isinstance(n, ast.FunctionDef) and n.name == "run_cmd")
        assert any(isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
                   and c.func.attr == "kubectl_run" and isinstance(c.func.value, ast.Name)
                   and c.func.value.id == "_lib_kubectl" for c in ast.walk(body))


# ---------------------------------------------------------------------------
# patch_legacy
# ---------------------------------------------------------------------------

class TestPatchLegacy:
    """patch_legacy() 測試。"""

    def test_set_custom_value(self):
        cm_data = {
            "data": {
                "config.yaml": yaml.dump({
                    "tenants": {"db-a": {"mysql_connection_usage_percent": "70"}},
                }),
            }
        }
        result = pc.patch_legacy(cm_data, "db-a", "mysql_connection_usage_percent", "50")
        patched = yaml.safe_load(result["data"]["config.yaml"])
        assert patched["tenants"]["db-a"]["mysql_connection_usage_percent"] == 50

    def test_set_default_removes_key(self):
        cm_data = {
            "data": {
                "config.yaml": yaml.dump({
                    "tenants": {"db-a": {"mysql_connection_usage_percent": "70", "cpu": "80"}},
                }),
            }
        }
        result = pc.patch_legacy(cm_data, "db-a", "mysql_connection_usage_percent", "default")
        patched = yaml.safe_load(result["data"]["config.yaml"])
        assert "mysql_connection_usage_percent" not in patched["tenants"]["db-a"]
        assert patched["tenants"]["db-a"]["cpu"] == "80"

    def test_set_default_removes_empty_tenant(self):
        cm_data = {
            "data": {
                "config.yaml": yaml.dump({
                    "tenants": {"db-a": {"mysql_connection_usage_percent": "70"}},
                }),
            }
        }
        result = pc.patch_legacy(cm_data, "db-a", "mysql_connection_usage_percent", "default")
        patched = yaml.safe_load(result["data"]["config.yaml"])
        # 空區塊保留：刪掉會把租戶除名
        assert patched["tenants"]["db-a"] == {}

    def test_new_tenant(self):
        cm_data = {
            "data": {
                "config.yaml": yaml.dump({"tenants": {}}),
            }
        }
        # #3832: a default-armed key — read in a tree with no root carrier.
        result = pc.patch_legacy(cm_data, "db-new", "container_cpu", "90")
        patched = yaml.safe_load(result["data"]["config.yaml"])
        assert patched["tenants"]["db-new"]["container_cpu"] == 90

    def test_no_tenants_key(self):
        # #3832: a default-armed key — read in a tree with no root carrier.
        cm_data = {"data": {"config.yaml": yaml.dump({"defaults": {"container_cpu": 50}})}}
        result = pc.patch_legacy(cm_data, "db-a", "container_cpu", "90")
        patched = yaml.safe_load(result["data"]["config.yaml"])
        assert patched["tenants"]["db-a"]["container_cpu"] == 90


# ---------------------------------------------------------------------------
# patch_multifile
# ---------------------------------------------------------------------------

class TestPatchMultifile:
    """patch_multifile() 測試。"""

    def test_set_custom_value(self):
        cm_data = {
            "data": {
                "_defaults.yaml": "defaults: {}",
                "db-a.yaml": "tenants:\n  db-a:\n    mysql_connection_usage_percent: '70'",
            }
        }
        result = pc.patch_multifile(cm_data, "db-a", "mysql_connection_usage_percent", "50")
        patched = yaml.safe_load(result["data"]["db-a.yaml"])
        assert patched["tenants"]["db-a"]["mysql_connection_usage_percent"] == 50

    def test_set_default_keeps_empty_tenant(self):
        cm_data = {
            "data": {
                "db-a.yaml": "tenants:\n  db-a:\n    mysql_connection_usage_percent: '70'",
            }
        }
        result = pc.patch_multifile(cm_data, "db-a", "mysql_connection_usage_percent", "default")
        patched = yaml.safe_load(result["data"]["db-a.yaml"])
        assert "mysql_connection_usage_percent" not in patched["tenants"]["db-a"]
        assert "db-a" in patched["tenants"]

    def test_new_tenant_file(self):
        # #3832: a default-armed key — read in a tree with no root carrier.
        cm_data = {"data": {}}
        result = pc.patch_multifile(cm_data, "db-new", "container_cpu", "90")
        patched = yaml.safe_load(result["data"]["db-new.yaml"])
        assert patched["tenants"]["db-new"]["container_cpu"] == 90

    def test_empty_existing_tenant_yaml(self):
        # #3832: a default-armed key — read in a tree with no root carrier.
        cm_data = {"data": {"db-a.yaml": ""}}
        result = pc.patch_multifile(cm_data, "db-a", "container_cpu", "90")
        patched = yaml.safe_load(result["data"]["db-a.yaml"])
        assert patched["tenants"]["db-a"]["container_cpu"] == 90


class TestPatchRefusesAKeyNoReaderReads:
    """#3489：patch-config 經 `da-guard write` 寫入；寫進一個沒有讀取端讀的鍵
    （拼錯）會讓樹變壞（worsens_tree，kind `unread`），拒絕、什麼都不寫；拼對的照寫。
    Tenant ids are fixture names (CLAUDE.md #9)."""

    _DATA = {"_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n",
             "t-a.yaml": "tenants:\n  t-a:\n    mysql_connection_usage_percent: '70'\n"}

    def test_a_misspelt_key_is_refused(self):
        with pytest.raises(pc.ConfigMapShapeError, match="unread") as exc:
            pc.patch_multifile({"data": dict(self._DATA)}, "t-a", "mysql_conections", "50")
        assert "mysql_conections" in str(exc.value)

    def test_the_key_spelled_right_is_written(self):
        result = pc.patch_multifile({"data": dict(self._DATA)}, "t-a", "mysql_connection_usage_percent", "50")
        assert yaml.safe_load(result["data"]["t-a.yaml"])["tenants"]["t-a"]["mysql_connection_usage_percent"] == 50


# ---------------------------------------------------------------------------
# apply_patch
# ---------------------------------------------------------------------------

class TestApplyPatch:
    """apply_patch() 測試（寫後驗收另見 test_patch_config_verify.py）。"""

    @pytest.mark.parametrize("mode,data", [
        ("legacy", {"config.yaml": yaml.dump({"tenants": {"db-a": {"cpu": "80"}}})}),
        ("multi-file", {"_defaults.yaml": "defaults: {}",
                        "db-a.yaml": "tenants:\n  db-a:\n    cpu: '80'"}),
    ])
    def test_writes_the_tenant_key_once(self, mode, data):
        cluster = FakeCluster(data)
        with mock.patch("patch_config.run_cmd", side_effect=cluster):
            pc.apply_patch({"metadata": {"resourceVersion": "1"}, "data": data},
                           mode, "db-a", "cpu", "90")
        assert len(cluster.patches) == 1
        (key, text), = cluster.patches[0]["data"].items()
        assert yaml.safe_load(text)["tenants"]["db-a"]["cpu"] == 90


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

class TestMainCLI:
    """main() CLI entry point 測試。"""

    @mock.patch("patch_config.run_cmd")
    def test_diff_mode(self, mock_run, capsys):
        cm_json = '{"data":{"_defaults.yaml":"defaults: {}","db-a.yaml":"tenants:\\n  db-a:\\n    cpu: 80"}}'
        mock_run.return_value = cm_json

        with mock.patch("sys.argv", [
            "patch_config.py", "--diff", "db-a", "cpu", "90",
        ]):
            run_main()
        out = capsys.readouterr().out
        assert "Config Change Preview" in out
        assert "Before" not in out
        assert "Current value: not read by this tool" in out

    @mock.patch("patch_config.run_cmd")
    def test_diff_json_mode(self, mock_run, capsys):
        cm_json = '{"data":{"_defaults.yaml":"defaults: {}","db-a.yaml":"tenants:\\n  db-a:\\n    cpu: 80"}}'
        mock_run.return_value = cm_json

        with mock.patch("sys.argv", [
            "patch_config.py", "--diff", "--json", "db-a", "cpu", "90",
        ]):
            run_main()
        import json
        out = json.loads(capsys.readouterr().out)
        assert out["changed"] is True
        assert out["before"] is None
        assert out["after"] == {"value": "90", "state": "custom: 90"}

    def test_json_without_diff_applies_and_prints_one_envelope(self, capsys):
        """`--json` 無 `--diff` 是 apply：stdout 恰好一份 envelope，其餘走 stderr。"""
        cluster = FakeCluster({"_defaults.yaml": "defaults: {}",
                               "db-a.yaml": "tenants:\n  db-a:\n    cpu: 80"})
        with mock.patch("patch_config.run_cmd", side_effect=cluster), \
                mock.patch("sys.argv", ["patch_config.py", "--json",
                                        "db-a", "cpu", "90"]):
            run_main()
        captured = capsys.readouterr()
        doc = json.loads(captured.out)
        assert (doc["status"], doc["exit_code"], doc["written"]) == (
            "applied", 0, True)
        assert "Success" in captured.err
        assert len(cluster.patches) == 1

    @pytest.mark.parametrize("flag", ["--js", "--j"])
    @mock.patch("patch_config.run_cmd")
    def test_abbreviated_json_flag_still_gets_an_envelope(self, mock_run, capsys, flag):
        """argparse 接受 `--js`＝`--json`；參數錯誤時 rc 2。#3617：caller error
        不印文件——stdout 留空、原因在 stderr（以前吐 `bad_arguments` envelope）。"""
        with mock.patch("sys.argv", ["patch_config.py", "tenant-x", "--diff", flag]):
            with pytest.raises(SystemExit) as exc_info:
                run_main()
        assert exc_info.value.code == 2
        out = capsys.readouterr()
        assert out.out == ""
        assert "ERROR: arguments rejected (usage above)" in out.err, out.err
        mock_run.assert_not_called()

    def test_apply_mode(self, capsys):
        cluster = FakeCluster({"_defaults.yaml": "defaults: {}",
                               "db-a.yaml": "tenants:\n  db-a:\n    cpu: 80"})
        with mock.patch("patch_config.run_cmd", side_effect=cluster), \
                mock.patch("sys.argv", ["patch_config.py", "db-a", "cpu", "90"]):
            run_main()
        out = capsys.readouterr().out
        assert "Success" in out


# ---------------------------------------------------------------------------
# #1927 / #1928 — 租戶的載體 key 看內容、不看檔名
# ---------------------------------------------------------------------------
# 這一組測的是 `locate_tenant_key` 這個唯一述詞，以及讀／寫兩條路徑都經過它。
# ⛔ fixture 刻意用中性名稱（tenant-x / team-x / other-t），不用 repo 的範例
# 租戶 id；其中「檔名 ≠ 租戶」那格正是 stem 比對必然看錯的形狀。

_DEFAULTS = "defaults:\n  cpu: 70\n"
_DEEP = "a: " + "[" * 1000 + "]" * 1000 + "\n"


def _cm(**data):
    return {"data": data}


def _decl(tenant, **metrics):
    return yaml.safe_dump({"tenants": {tenant: metrics}})


def _exporter_keys(text):
    """`text` read the way the exporter reads it (`da-guard parse-tree`):
    keys as source text."""
    return exporter_reading(text)


def _own(cm, tenant, metric):
    """(key, source text) of `metric` in `tenant`'s block, read the way
    build_patch reads it — the read-back for locating and write tests."""
    key, block = pc.tenant_block(cm, tenant)
    return key, pc._text(block[metric])


class TestLocateTenantKey:
    """`locate_tenant_key`：哪一個 key 的 `tenants:` 宣告了這個租戶。"""

    def test_yml_carrier_is_found(self):
        cm = _cm(**{"_defaults.yaml": _DEFAULTS,
                    "tenant-x.yml": _decl("tenant-x", cpu="50")})
        assert pc.locate_tenant_key(cm, "tenant-x") == "tenant-x.yml"

    def test_uppercase_yaml_carrier_is_found(self):
        cm = _cm(**{"_defaults.yaml": _DEFAULTS,
                    "TENANT-X.YAML": _decl("tenant-x", cpu="50")})
        assert pc.locate_tenant_key(cm, "tenant-x") == "TENANT-X.YAML"

    def test_key_name_differs_from_tenant(self):
        cm = _cm(**{"_defaults.yaml": _DEFAULTS,
                    "team-x.yaml": _decl("tenant-x", cpu="50")})
        assert pc.locate_tenant_key(cm, "tenant-x") == "team-x.yaml"

    def test_same_named_key_that_does_not_declare_the_tenant_is_not_it(self):
        """`tenant-x.yaml` 存在但宣告的是別的租戶 ⇒ 它不是 tenant-x 的載體。"""
        cm = _cm(**{"_defaults.yaml": _DEFAULTS,
                    "tenant-x.yaml": _decl("other-t", cpu="1"),
                    "team-x.yaml": _decl("tenant-x", cpu="50")})
        assert pc.locate_tenant_key(cm, "tenant-x") == "team-x.yaml"

    def test_two_keys_declaring_one_tenant_is_refused_naming_both(self):
        cm = _cm(**{"_defaults.yaml": _DEFAULTS,
                    "tenant-x.yaml": _decl("tenant-x", cpu="50"),
                    "tenant-x.yml": _decl("tenant-x", cpu="60")})
        with pytest.raises(pc.ConfigMapShapeError) as exc:
            pc.locate_tenant_key(cm, "tenant-x")
        assert "tenant-x.yaml" in str(exc.value)
        assert "tenant-x.yml" in str(exc.value)

    @pytest.mark.parametrize("broken", [
        "tenants: {tenant-x: [unclosed\n",
        "tenants:\n  other-t: {}\n  other-t: {}\n",
        _DEEP,
        "tenants:\n  ? [a]\n  : {}\n",
    ], ids=["syntax", "tenants-duplicate", "too-deep", "tenants-non-scalar-key"])
    def test_other_key_read_past_does_not_block_the_target(self, broken):
        cm = _cm(**{"_defaults.yaml": _DEFAULTS,
                    "tenant-x.yaml": _decl("tenant-x", cpu="50"),
                    "broken.yaml": broken})
        assert pc.locate_tenant_key(cm, "tenant-x") == "tenant-x.yaml"
        assert pc.build_patch(cm, "multi-file", "tenant-x", "cpu", "6") is not None

    def test_merge_key_in_other_tenants_declares_what_yaml_v3_expands(self):
        """`<<` 藏的宣告：ADR-036 §2 起宣告取自 da-guard parse-tree，它照 yaml.v3
        展開 merge——`u` 是 other.yaml 宣告的租戶，不擋 tenant-x。"""
        cm = _cm(**{"_defaults.yaml": _DEFAULTS,
                    "tenant-x.yaml": _decl("tenant-x", cpu="50"),
                    "other.yaml": "b: &b {u: {}}\ntenants:\n  <<: *b\n"})
        assert pc.locate_tenant_key(cm, "tenant-x") == "tenant-x.yaml"
        assert pc.locate_tenant_key(cm, "u") == "other.yaml"

    def test_defaults_deep_duplicate_does_not_block_writes(self):
        cm = _cm(**{"_defaults.yaml": "defaults:\n  cpu: 1\n  cpu: 2\n",
                    "tenant-x.yaml": _decl("tenant-x", cpu="50")})
        assert pc.build_patch(cm, pc.detect_mode(cm), "tenant-x", "cpu", "6")

    @pytest.mark.parametrize("own", [
        "tenants: {tenant-x: [unclosed\n",
        "tenants:\n  tenant-x: {}\n  tenant-x: {}\n",
        "[" * 20000 + "]" * 20000 + "\n",
    ], ids=["syntax", "tenants-duplicate", "past-yaml-v3-depth"])
    def test_broken_own_key_fails_read_and_write(self, own):
        cm = _cm(**{"_defaults.yaml": _DEFAULTS, "tenant-x.yaml": own})
        with pytest.raises(pc.ConfigMapShapeError, match="tenant-x.yaml"):
            pc.tenant_block(cm, "tenant-x")
        with pytest.raises(pc.ConfigMapShapeError, match="tenant-x.yaml"):
            pc.patch_multifile(cm, "tenant-x", "cpu", "6")

    def test_tenants_block_in_reserved_key_is_not_a_declaration(self):
        cm = _cm(**{"_defaults.yaml": _DEFAULTS + "tenants:\n  tenant-x: {cpu: 1}\n",
                    "_profiles.yaml": _decl("tenant-x", cpu="2")})
        assert pc.locate_tenant_key(cm, "tenant-x") is None

    def test_hidden_key_is_not_a_declaration(self):
        cm = _cm(**{"_defaults.yaml": _DEFAULTS,
                    ".tenant-x.yaml": _decl("tenant-x", cpu="1"),
                    "tenant-x.yaml": _decl("tenant-x", cpu="50")})
        assert pc.locate_tenant_key(cm, "tenant-x") == "tenant-x.yaml"

    def test_reserved_key_does_not_make_a_real_carrier_ambiguous(self):
        cm = _cm(**{"_defaults.yaml": _DEFAULTS + "tenants:\n  tenant-x: {cpu: 1}\n",
                    "tenant-x.yaml": _decl("tenant-x", cpu="50")})
        assert pc.locate_tenant_key(cm, "tenant-x") == "tenant-x.yaml"


class TestDefaultsKeyDetection:
    """`_defaults` 的偵測：大小寫摺疊、.yaml/.yml 兩種拼法。"""

    def test_defaults_yml_is_multi_file(self):
        cm = _cm(**{"_defaults.yml": _DEFAULTS,
                    "tenant-x.yaml": _decl("tenant-x", cpu="50")})
        assert pc.detect_mode(cm) == "multi-file"

    def test_uppercase_defaults_is_multi_file(self):
        cm = _cm(**{"_DEFAULTS.YAML": _DEFAULTS})
        assert pc.detect_mode(cm) == "multi-file"

    def test_two_keys_folding_to_defaults_is_refused(self):
        cm = _cm(**{"_defaults.yaml": _DEFAULTS, "_Defaults.yml": _DEFAULTS})
        with pytest.raises(pc.ConfigMapShapeError) as exc:
            pc.detect_mode(cm)
        assert "_defaults.yaml" in str(exc.value)
        assert "_Defaults.yml" in str(exc.value)

    def test_neither_defaults_nor_config_yaml_is_refused(self):
        with pytest.raises(pc.ConfigMapShapeError):
            pc.detect_mode(_cm(**{"tenant-x.yaml": _decl("tenant-x", cpu="1")}))

    def test_legacy_is_still_recognised(self):
        assert pc.detect_mode(_cm(**{"config.yaml": "tenants: {}\n"})) == "legacy"


class TestWritePathUsesTheLocator:
    """寫入路徑 patch 的是定位到的那個 key，不管它叫什麼。"""

    def test_existing_yml_carrier_is_patched_not_a_new_yaml(self):
        cm = _cm(**{"_defaults.yaml": _DEFAULTS,
                    "tenant-x.yml": _decl("tenant-x", cpu="50")})
        patch = pc.patch_multifile(cm, "tenant-x", "cpu", "90")
        assert list(patch["data"]) == ["tenant-x.yml"]
        assert yaml.safe_load(patch["data"]["tenant-x.yml"]) == {
            "tenants": {"tenant-x": {"cpu": 90}}}

    def test_carrier_named_differently_is_patched_in_place(self):
        cm = _cm(**{"_defaults.yaml": _DEFAULTS,
                    "team-x.yaml": _decl("tenant-x", cpu="50")
                    + "# kept\n"})
        patch = pc.patch_multifile(cm, "tenant-x", "cpu", "default")
        assert list(patch["data"]) == ["team-x.yaml"]

    def test_default_for_undeclared_tenant_is_a_noop(self):
        cm = _cm(**{"_defaults.yaml": _DEFAULTS,
                    "other-t.yaml": _decl("other-t", cpu="1")})
        assert pc.patch_multifile(cm, "tenant-x", "cpu", "default") is None

    def test_concrete_value_for_undeclared_tenant_creates_its_key(self):
        cm = _cm(**{"_defaults.yaml": _DEFAULTS})
        patch = pc.patch_multifile(cm, "tenant-x", "cpu", "90")
        assert list(patch["data"]) == ["tenant-x.yaml"]

    def test_write_refuses_when_two_keys_declare_the_tenant(self):
        cm = _cm(**{"_defaults.yaml": _DEFAULTS,
                    "a.yaml": _decl("tenant-x", cpu="1"),
                    "b.yml": _decl("tenant-x", cpu="2")})
        with pytest.raises(pc.ConfigMapShapeError):
            pc.patch_multifile(cm, "tenant-x", "cpu", "90")

    @mock.patch("patch_config.run_cmd")
    def test_cli_default_for_undeclared_tenant_writes_nothing(self, mock_run,
                                                              capsys):
        """對一個沒讀到的租戶送 `default` 的呼叫端：不得順手建出新租戶。"""
        cm = _cm(**{"_defaults.yaml": _DEFAULTS})
        mock_run.side_effect = [json.dumps(cm)]
        with mock.patch("sys.argv",
                        ["patch_config.py", "tenant-x", "cpu", "default"]):
            run_main()  # rc 0：不得 SystemExit
        assert mock_run.call_count == 1  # 只有 get，沒有 patch
        assert "No-op" in capsys.readouterr().err

    @mock.patch("patch_config.run_cmd")
    def test_cli_ambiguous_tenant_exits_2_and_applies_nothing(self, mock_run,
                                                              capsys):
        cm = _cm(**{"_defaults.yaml": _DEFAULTS,
                    "a.yaml": _decl("tenant-x", cpu="1"),
                    "b.yaml": _decl("tenant-x", cpu="2")})
        mock_run.side_effect = [json.dumps(cm)]
        with mock.patch("sys.argv",
                        ["patch_config.py", "tenant-x", "cpu", "90"]):
            with pytest.raises(SystemExit) as exc:
                run_main()
        assert exc.value.code == 2
        assert mock_run.call_count == 1
        assert "a.yaml" in capsys.readouterr().err



# ---------------------------------------------------------------------------
# 載體與值的形狀
# ---------------------------------------------------------------------------

class TestCarrierAndValueShapes:

    def test_non_yaml_key_is_not_a_carrier(self):
        """副檔名是候選條件之一——`notes.txt` 裡的 `tenants:` 不算宣告。"""
        cm = _cm(**{"_defaults.yaml": _DEFAULTS,
                    "notes.txt": _decl("tenant-x", cpu="1"),
                    "tenant-x.yaml": _decl("tenant-x", cpu="50")})
        assert pc.locate_tenant_key(cm, "tenant-x") == "tenant-x.yaml"

    @pytest.mark.parametrize("tid", ["010", "yes"])
    def test_tenant_id_is_the_key_text(self, tid):
        cm = _cm(**{"_defaults.yaml": _DEFAULTS,
                    "tx.yaml": f"tenants:\n  {tid}:\n    cpu: '5'\n"})
        assert pc.locate_tenant_key(cm, tid) == "tx.yaml"
        assert _own(cm, tid, "cpu") == ("tx.yaml", "5")

    def test_legacy_reads_a_carrier_other_than_config_yaml(self):
        """legacy 版面下租戶在 `extra.yaml`，不是 `config.yaml`。"""
        cm = _cm(**{"config.yaml": "defaults:\n  m: 1\n",
                    "extra.yaml": "tenants:\n  tb: {m: '2'}\n"})
        assert _own(cm, "tb", "m") == ("extra.yaml", "2")

    def test_legacy_default_keeps_the_empty_block_outside_config_yaml(self):
        """`config.yaml` 以外的載體裡，刪掉空區塊會把租戶除名。"""
        cm = _cm(**{"config.yaml": "tenants: {}\n",
                    "extra.yaml": "tenants:\n  tb: {m: '2'}\n"})
        patch = pc.patch_legacy(cm, "tb", "m", "default")
        assert yaml.safe_load(patch["data"]["extra.yaml"]) == {"tenants": {"tb": {}}}

    def test_legacy_default_keeps_the_empty_block_in_config_yaml_too(self):
        """還原成 default 後租戶仍被宣告（空區塊）。"""
        cm = _cm(**{"config.yaml": "tenants:\n  tb: {m: '2'}\n"})
        patch = pc.patch_legacy(cm, "tb", "m", "default")
        assert yaml.safe_load(patch["data"]["config.yaml"]) == {"tenants": {"tb": {}}}
        assert pc.tenant_block(_cm(**patch["data"]), "tb") == ("config.yaml", {})

    @pytest.mark.parametrize("raw,exporter_text", [
        ("'70'", "70"), ("70", "70"), ("0.5", "0.5"), ("disable", "disable"),
        ("010", "010"), ("1:30", "1:30"), ("0b11", "0b11"), ("1_000", "1_000"),
        ("true", "true"), ("yes", "yes"), ("'010'", "010"), ("|-\n      y", "y"),
        ("!!int 010", "010"), ("!!float 80", "80"), ("!!bool true", "true"),
    ])
    def test_scalar_is_read_as_exporter_text_and_survives_a_write_back(
            self, raw, exporter_text):
        """讀 → 用 patch-config 寫回 → 再讀：兩次都是 exporter 看到的原文。
        None：da-guard write 判定寫回的就是原檔（`70` 寫回 `70`，#3206），不送 patch。"""
        cm = _cm(**{"_defaults.yaml": _DEFAULTS,
                    "tenant-x.yaml": f"tenants:\n  tenant-x:\n    cpu: {raw}\n"})
        assert _own(cm, "tenant-x", "cpu") == ("tenant-x.yaml", exporter_text)
        patch = pc.patch_multifile(cm, "tenant-x", "cpu", exporter_text)
        written = {} if patch is None else patch["data"]
        assert _own(_cm(**{**cm["data"], **written}), "tenant-x", "cpu") == (
            "tenant-x.yaml", exporter_text)

    @pytest.mark.parametrize("block", ["5", "[a]", "'str'"])
    def test_tenant_block_that_is_not_a_mapping_is_refused(self, block):
        """讀取不得當成空區塊、寫入不得靜默蓋成 {}。"""
        cm = _cm(**{"_defaults.yaml": _DEFAULTS,
                    "tenant-x.yaml": f"tenants:\n  tenant-x: {block}\n"})
        with pytest.raises(pc.ConfigMapShapeError, match="not a mapping"):
            pc.tenant_block(cm, "tenant-x")
        with pytest.raises(pc.ConfigMapShapeError, match="not a mapping"):
            pc.patch_multifile(cm, "tenant-x", "cpu", "9")

    def test_null_tenant_block_is_an_empty_registered_tenant(self):
        cm = _cm(**{"_defaults.yaml": _DEFAULTS,
                    "tenant-x.yaml": "tenants:\n  tenant-x:\n"})
        assert pc.tenant_block(cm, "tenant-x") == ("tenant-x.yaml", {})

    @pytest.mark.parametrize("defaults", ["defaults: [unclosed\n", "- a\n"])
    def test_unusable_defaults_blocks_neither_apply_nor_diff(self, defaults):
        """`--diff` 不再讀平台層（#1950），所以與 apply 一樣不被它擋。"""
        cm = _cm(**{"_defaults.yaml": defaults,
                    "tenant-x.yaml": _decl("tenant-x", cpu="5")})
        assert pc.build_patch(cm, pc.detect_mode(cm), "tenant-x", "cpu", "9")
        assert pc.diff_preview(cm, "multi-file", "tenant-x", "cpu", "9")["changed"]

    @pytest.mark.parametrize("tenant", ["_x", ".x", "_defaults"])
    def test_new_key_that_is_not_a_carrier_is_refused(self, tenant):
        """`_x.yaml`／`.x.yaml`／`_defaults.yaml` 不會被讀成租戶載體。"""
        with pytest.raises(pc.ConfigMapShapeError):
            pc.patch_multifile(_cm(**{"_defaults.yaml": _DEFAULTS}),
                               tenant, "cpu", "9")

    def test_legacy_empty_config_yaml_is_not_reported_missing(self):
        """key 在、內容空，不是「not found」。"""
        # #3832: a default-armed key — read in a tree with no root carrier.
        patch = pc.patch_legacy(_cm(**{"config.yaml": ""}), "tb", "container_memory", "1")
        assert yaml.safe_load(patch["data"]["config.yaml"]) == {
            "tenants": {"tb": {"container_memory": 1}}}

    @pytest.mark.parametrize("word", ["Default", "DEFAULT"])
    def test_default_is_case_insensitive(self, word):
        cm = _cm(**{"_defaults.yaml": _DEFAULTS,
                    "tenant-x.yaml": _decl("tenant-x", cpu="5")})
        patch = pc.patch_multifile(cm, "tenant-x", "cpu", word)
        assert yaml.safe_load(patch["data"]["tenant-x.yaml"]) == {
            "tenants": {"tenant-x": {}}}
        assert pc.patch_multifile(_cm(**{"_defaults.yaml": _DEFAULTS}),
                                  "tenant-x", "cpu", word) is None


# ---------------------------------------------------------------------------
# 節點讀取：只讀原文、不建構；歧義一律拒絕
# ---------------------------------------------------------------------------

_T = "tenants:\n  tenant-x:\n    cpu: '5'\n"


def _two(text, other=None):
    data = {"_defaults.yaml": _DEFAULTS, "tenant-x.yaml": text}
    if other is not None:
        data["other-t.yaml"] = other
    return _cm(**data)


class TestNodeReader:

    @pytest.mark.parametrize("other", [
        "tenants:\n  other-t:\n    note: 2020-13-45\n",
        "tenants:\n  other-t:\n    cpu: !foo 80\n",
    ])
    def test_value_pyyaml_cannot_construct_does_not_block_other_tenants(
            self, other):
        cm = _two(_T, other)
        assert _own(cm, "tenant-x", "cpu") == ("tenant-x.yaml", "5")

    def test_custom_tag_value_makes_the_key_unreadable(self):
        """parse-tree 的封閉清單：`!foo` 不在允許的 tag 裡，整份讀不了（ADR-036 §2）。"""
        cm = _two("tenants:\n  tenant-x:\n    cpu: !foo 80\n")
        with pytest.raises(pc.ConfigMapShapeError, match="tag_not_allowed"):
            pc.tenant_block(cm, "tenant-x")

    @pytest.mark.parametrize("text", [
        "tenants:\n  tenant-x:\n    cpu: '1'\n    cpu: '2'\n",
        "misc:\n  a: 1\n  a: 2\ntenants:\n  tenant-x: {}\n",
    ], ids=["metric", "elsewhere"])
    def test_duplicate_key_is_refused(self, text):
        with pytest.raises(pc.ConfigMapShapeError, match="twice"):
            pc.tenant_block(_two(text), "tenant-x")

    @pytest.mark.parametrize("text", [
        "b: &b {cpu: '5'}\ntenants:\n  tenant-x:\n    <<: *b\n",
        "b: &b {tenant-x: {}}\ntenants:\n  <<: *b\n",
    ], ids=["in-block", "in-tenants"])
    def test_merge_key_on_the_lookup_path_is_read_as_yaml_v3_expands_it(self, text):
        """ADR-036 §2：讀取依 parse-tree，`<<` 照 yaml.v3 展開；寫回由寫入前的
        parse-tree 確認判（展開後內容相同即放行）。"""
        cm = _two(text)
        key, block = pc.tenant_block(cm, "tenant-x")
        assert key == "tenant-x.yaml"
        assert pc._text(block["cpu"]) == "5" if "cpu" in text else block == {}
        written = pc.patch_multifile(cm, "tenant-x", "cpu", "6")["data"]
        assert _own(_cm(**{**cm["data"], **written}), "tenant-x", "cpu") == (
            "tenant-x.yaml", "6")

    def test_merge_key_off_the_lookup_path_is_read_past(self):
        """他租戶區塊裡的 `<<` 不擋 tenant-x。"""
        other = "b: &b {cpu: '1'}\ntenants:\n  other-t:\n    <<: *b\n"
        assert _own(_two(_T, other), "tenant-x", "cpu") == ("tenant-x.yaml", "5")

    def test_null_tenant_key_makes_the_key_unreadable(self):
        """null key 在 parse-tree 的封閉清單裡（null_key）：整份讀不了。"""
        cm = _two("tenants:\n  ~: {cpu: '1'}\n  tenant-x: {cpu: '5'}\n")
        with pytest.raises(pc.ConfigMapShapeError, match="null_key"):
            pc.tenant_block(cm, "tenant-x")

    def test_non_scalar_key_on_the_lookup_path_is_refused(self):
        text = "tenants:\n  ? [a]\n  : {}\n  tenant-x: {cpu: '5'}\n"
        with pytest.raises(pc.ConfigMapShapeError, match="non_scalar_key"):
            pc.tenant_block(_two(text), "tenant-x")

    def test_a_second_document_makes_the_key_unreadable(self):
        """parse-tree：多份文件是讀不了（multiple_documents），不是只讀第一份。"""
        cm = _two(_T + "---\ntenants:\n  other-t: {}\n")
        with pytest.raises(pc.ConfigMapShapeError, match="multiple_documents"):
            pc.tenant_block(cm, "tenant-x")

    @pytest.mark.parametrize("text", ["\ufeff" + _T, _T.replace("\n", "\r\n")],
                             ids=["bom", "crlf"])
    def test_bom_and_crlf_carriers(self, text):
        cm = _two(text)
        assert _own(cm, "tenant-x", "cpu") == ("tenant-x.yaml", "5")
        written = pc.patch_multifile(cm, "tenant-x", "cpu", "6")["data"]
        assert _own(_cm(**{**cm["data"], **written}), "tenant-x", "cpu") == (
            "tenant-x.yaml", "6")


class TestDiffChanged:
    """`--diff` 的 `changed` 是 apply 自己的判定；`before` 一律 None（#1950）。"""

    @pytest.mark.parametrize("data", [
        {"_defaults.yaml": _DEFAULTS},
        {"_defaults.yaml": _DEFAULTS, "tenant-x.yaml": _decl("tenant-x", mem="1")},
    ], ids=["tenant-undeclared", "metric-absent"])
    def test_default_that_apply_skips_is_not_a_change(self, data):
        cm = _cm(**data)
        diff = pc.diff_preview(cm, "multi-file", "tenant-x", "cpu", "default")
        assert diff["changed"] is False
        assert diff["before"] is None
        assert pc.patch_multifile(cm, "tenant-x", "cpu", "default") is None

    def test_default_that_removes_a_value_is_a_change(self):
        cm = _two(_T)
        assert pc.diff_preview(cm, "multi-file", "tenant-x", "cpu",
                               "default")["changed"] is True
        assert pc.patch_multifile(cm, "tenant-x", "cpu", "default") is not None

    def test_apply_writes_despite_an_unparseable_defaults_key(self):
        cluster = FakeCluster({"_defaults.yaml": "defaults: [unclosed\n",
                               "tenant-x.yaml": _T})
        with mock.patch("patch_config.run_cmd", side_effect=cluster), \
                mock.patch("sys.argv", ["patch_config.py", "tenant-x", "cpu", "9"]):
            run_main()
        assert len(cluster.patches) == 1


    @pytest.mark.parametrize("defaults,tenant,value", [
        ("defaults:\n  cpu: '70'\n", "tenants:\n  tenant-x: {}\n", "70"),
    ], ids=["inherited-same-number"])
    def test_changed_is_what_apply_would_write(self, defaults, tenant, value):
        cm = _cm(**{"_defaults.yaml": defaults, "tenant-x.yaml": tenant})
        diff = pc.diff_preview(cm, "multi-file", "tenant-x", "cpu", value)
        assert diff["changed"] is True
        assert pc.patch_multifile(cm, "tenant-x", "cpu", value)["data"] != cm["data"]

    def test_none_typed_over_a_null_is_no_no_op(self):
        # `None` over `cpu: ~` is not "the same value" (it would be the
        # string "None"); since #3206 10c-1 it is refused rather than
        # written: the exporter cannot read it (validation's
        # value_unparsed), and a write may not worsen the tree.
        cm = _cm(**{"_defaults.yaml": _DEFAULTS, "tenant-x.yaml": "tenants:\n  tenant-x:\n    cpu: ~\n"})
        for run in (lambda: pc.diff_preview(cm, "multi-file", "tenant-x", "cpu", "None"),
                    lambda: pc.patch_multifile(cm, "tenant-x", "cpu", "None")):
            with pytest.raises(pc.ConfigMapShapeError, match="worsens_tree.*value_unparsed"):
                run()


class TestWriteScope:
    """寫入只改宣告單一租戶的 key；legacy 的 `config.yaml` 例外。"""

    _SHARED = "tenants:\n  tenant-x: {cpu: '5'}\n  other-t: {cpu: '1'}\n"

    def test_key_declaring_two_tenants_is_refused_naming_it(self):
        cm = _cm(**{"_defaults.yaml": _DEFAULTS, "shared.yaml": self._SHARED})
        with pytest.raises(pc.ConfigMapShapeError, match="shared.yaml"):
            pc.patch_multifile(cm, "tenant-x", "cpu", "6")

    def test_legacy_non_config_yaml_key_declaring_two_tenants_is_refused(self):
        cm = _cm(**{"config.yaml": "defaults: {}\n", "extra.yaml": self._SHARED})
        with pytest.raises(pc.ConfigMapShapeError, match="extra.yaml"):
            pc.patch_legacy(cm, "tenant-x", "cpu", "6")

    def test_legacy_config_yaml_may_declare_several(self):
        """對照組：本組「必須成功」的成員。"""
        cm = _cm(**{"config.yaml": self._SHARED})
        patched = yaml.safe_load(pc.patch_legacy(cm, "tenant-x", "cpu", "6")
                                 ["data"]["config.yaml"])
        assert patched["tenants"] == {"tenant-x": {"cpu": 6},
                                      "other-t": {"cpu": "1"}}

    def test_self_referential_alias_makes_the_key_unreadable(self):
        """yaml.v3 拒收自我參照的 alias（parse-tree decode_error）：不寫。"""
        cm = _two("a: &x [*x]\n" + _T)
        with pytest.raises(pc.ConfigMapShapeError, match="decode_error"):
            pc.patch_multifile(cm, "tenant-x", "cpu", "6")

    def test_an_anchor_shared_block_is_refused_before_the_write(self):
        """ADR-036 §2：改寫共用 anchor 的區塊會連帶改到另一個租戶——da-guard write
        （#3206）判定重新輸出會改到 `tenants.other-t.cpu`，整份拒寫（先前要等
        寫入後由 exporter 驗收才回滾，#1950 列 9）。"""
        cm = _cm(**{"config.yaml": "tenants:\n  tenant-x: &s {cpu: '5'}\n"
                                   "  other-t: *s\n"})
        with pytest.raises(pc.ConfigMapShapeError,
                           match=r"not_round_trippable.*tenants\.other-t\.cpu"):
            pc.patch_legacy(cm, "tenant-x", "cpu", "6")

    def test_an_untouched_spelling_is_written_as_it_was(self):
        """未動到的 `!!float 1`、`~` 照原樣寫回（da-guard write 只改被編輯的節點，
        #3206；PyYAML 改寫時前者會變成 `1.0` 而整份拒寫）。"""
        cm = _two("tenants:\n  tenant-x:\n    cpu: '5'\n    mem: !!float 1\n")
        text = pc.patch_multifile(cm, "tenant-x", "cpu", "6")["data"]["tenant-x.yaml"]
        assert "mem: !!float 1\n" in text and "cpu: 6\n" in text, text
        cm = _two("tenants:\n  tenant-x:\n    cpu: '5'\n    mem: ~\n")
        assert "mem: ~" in pc.patch_multifile(cm, "tenant-x", "cpu", "6")["data"]["tenant-x.yaml"]


# What da-guard parse-tree cannot read (ADR-036 §2). A TAB separator and
# 1000-deep nesting were here while PyYAML read the keys: yaml.v3 reads both
# (`test_a_file_yaml_v3_reads_declares_its_tenant`).
_UNREADABLE = {
    "syntax": "tenants: {tenant-x: [unclosed\n",
    "root-duplicate": "a: 1\na: 2\ntenants:\n  tenant-x: {cpu: '70'}\n",
    "tenants-duplicate": "tenants:\n  tenant-x: {}\n  tenant-x: {}\n",
    "past-yaml-v3-depth": "[" * 20000 + "]" * 20000 + "\n",
}


class TestUnreadableKeyWithUndeclaredTenant:
    """找不到宣告、又有 key 讀不了 ⇒ 拒絕並點名該 key。"""

    @pytest.mark.parametrize("path", ["default", "diff", "concrete"])
    @pytest.mark.parametrize("text", list(_UNREADABLE.values()), ids=list(_UNREADABLE))
    def test_is_refused_naming_the_key(self, text, path):
        cm = _cm(**{"_defaults.yaml": _DEFAULTS, "team-x.yaml": text})
        with pytest.raises(pc.ConfigMapShapeError, match="team-x.yaml"):
            if path in ("default", "concrete"):
                pc.build_patch(cm, "multi-file", "tenant-x", "cpu",
                               "default" if path == "default" else "9")
            else:
                pc.diff_preview(cm, "multi-file", "tenant-x", "cpu", "9")

    @pytest.mark.parametrize("text", list(_UNREADABLE.values()), ids=list(_UNREADABLE))
    def test_declared_tenant_is_unaffected(self, text):
        """對照組：本組「必須成功」的成員。"""
        cm = _two(_T, text)
        assert _own(cm, "tenant-x", "cpu") == ("tenant-x.yaml", "5")
        assert pc.build_patch(cm, "multi-file", "tenant-x", "cpu", "default")
        assert pc.diff_preview(cm, "multi-file", "tenant-x", "cpu", "9")["changed"]


class TestDecisionsAreParseTrees:
    """ADR-036 §2：誰宣告租戶、區塊裡有什麼，取自 da-guard parse-tree。"""

    def test_a_file_yaml_v3_reads_declares_its_tenant(self):
        """TAB 分隔：PyYAML 讀不了，yaml.v3 照讀——team-x.yaml 宣告 tenant-x；
        改寫的文字也是 Go 的（da-guard write，#3206），所以照樣改得了。"""
        cm = _cm(**{"_defaults.yaml": _DEFAULTS,
                    "team-x.yaml": 'tenants:\n  tenant-x:\n    cpu:\t"70"\n'})
        assert pc.locate_tenant_key(cm, "tenant-x") == "team-x.yaml"
        assert _own(cm, "tenant-x", "cpu") == ("team-x.yaml", "70")
        written = pc.patch_multifile(cm, "tenant-x", "cpu", "9")["data"]
        assert list(written) == ["team-x.yaml"]
        assert _own(_cm(**{**cm["data"], **written}), "tenant-x", "cpu") == ("team-x.yaml", "9")

    def test_an_unquoted_yes_tenant_is_the_string_yaml_v3_reads(self):
        """`yes:` 是 yaml.v3 的字串鍵 "yes"（PyYAML 讀成 True）。"""
        cm = _two("tenants:\n  yes: {cpu: '5'}\n")
        assert pc.locate_tenant_key(cm, "yes") == "tenant-x.yaml"
        assert pc.locate_tenant_key(cm, "True") is None


class TestReaderBounds:

    @pytest.mark.parametrize("cm", [{"data": ["x"]}, ["x"]])
    def test_data_that_is_not_a_mapping_is_a_shape_error(self, cm):
        with pytest.raises(pc.ConfigMapShapeError, match="not a mapping"):
            pc.detect_mode(cm)


class TestNoOpIsDaGuardsToSay:
    """#3206 review：「有沒有變」是 da-guard write 判的，本工具不抄捷徑。"""

    def test_typing_the_written_string_keeps_its_type(self):
        """`cpu: '50'`（字串）、打 `50`：不是型別變更，是 no-op；檔不動。"""
        cm = _two("tenants:\n  tenant-x:\n    cpu: '50'\n")
        assert pc.build_patch(cm, "multi-file", "tenant-x", "cpu", "50") is None
        assert pc.diff_preview(cm, "multi-file", "tenant-x", "cpu", "50")["changed"] is False
        # 對照組：真的換值時照樣寫，且寫成數字
        text = pc.build_patch(cm, "multi-file", "tenant-x", "cpu", "60")["data"]["tenant-x.yaml"]
        assert "cpu: 60\n" in text, text

    def test_typing_null_over_a_null_is_a_change(self):
        """`cpu: null`（`!!null`）、打 `null`：會是字串 `"null"`，不是 no-op；
        exporter 讀不了那個字串（驗證的 value_unparsed），寫入不得讓樹變壞，
        所以拒寫（#3206 10c-1：`worsens_tree`），不是當成沒變。"""
        cm = _two("tenants:\n  tenant-x:\n    cpu: null\n")
        with pytest.raises(pc.ConfigMapShapeError, match="worsens_tree.*value_unparsed"):
            pc.build_patch(cm, "multi-file", "tenant-x", "cpu", "null")

    def test_a_no_op_on_a_key_validation_names_is_refused(self):
        """改完（沒變）的 key exporter 仍讀不進去：拒寫（read_back_mismatch），
        不是 no-op；`default` 刪一個不存在的 key 也一樣。"""
        cm = _two("tenants:\n  tenant-x:\n    cpu: 5\n    mem:\n      default: [1]\n")
        for value in ("5", "default"):
            metric = "cpu" if value == "5" else "nope"
            with pytest.raises(pc.ConfigMapShapeError, match="read_back_mismatch.*verdict"):
                pc.build_patch(cm, "multi-file", "tenant-x", metric, value)

    def test_a_legacy_config_yaml_of_comments_only_is_patched(self):
        """只有註解的 `config.yaml` 當成空檔改（da-guard write），註解留在最前面。"""
        # #3832: a default-armed key — read in a tree with no root carrier.
        patch = pc.patch_legacy(_cm(**{"config.yaml": "# c\n"}), "tb", "container_memory", "1")
        assert patch["data"]["config.yaml"] == "# c\ntenants:\n  tb:\n    container_memory: 1\n", patch


class TestSameValueAndUnrelatedCarriers:

    def test_setting_the_current_value_is_not_a_change(self):
        cm = _two("tenants:\n  tenant-x:\n    cpu: 70  # note\n")
        assert pc.diff_preview(cm, "multi-file", "tenant-x", "cpu", "70")["changed"] is False
        assert pc.build_patch(cm, "multi-file", "tenant-x", "cpu", "70") is None

    @pytest.mark.parametrize("other", [
        "tenants:\n  other-t:\n    cpu: '1'\n    cpu: '2'\n",
        "? [a]\n: 1\ntenants:\n  other-t: {cpu: '1'}\n",
    ], ids=["nested-duplicate", "root-non-scalar-key"])
    def test_unrelated_carrier_shape_does_not_block_the_target(self, other):
        cm = _two(_T, other)
        assert _own(cm, "tenant-x", "cpu") == ("tenant-x.yaml", "5")
        assert pc.diff_preview(cm, "multi-file", "tenant-x", "cpu", "6")["changed"]
        assert pc.patch_multifile(cm, "tenant-x", "cpu", "6") is not None


class TestWriteAndCliEdges:

    @pytest.mark.parametrize("tenants", ["[a, b]", "5"])
    def test_tenants_that_is_not_a_mapping_is_not_overwritten(self, tenants):
        cm = _cm(**{"_defaults.yaml": _DEFAULTS, "ta.yaml": f"tenants: {tenants}\n"})
        with pytest.raises(pc.ConfigMapShapeError, match="not a YAML mapping"):
            pc.patch_multifile(cm, "ta", "k", "3")

    @pytest.mark.parametrize("tid", ["010", "yes", "8"])
    def test_a_tenant_yaml_would_retype_is_patched_under_its_own_id(self, tid):
        """#2216 / #2237: the rewrite read the key with PyYAML's typing, so
        `010:` came back `8:` and the write was refused (fail-closed; a
        tenant `8` could not be patched at all). The key is now read as the
        exporter reads it — its source text — and written back as that id."""
        cm = _cm(**{"_defaults.yaml": _DEFAULTS,
                    "t.yaml": f"tenants:\n  {tid}: {{m: '1', n: '2'}}\n"})
        patch = pc.patch_multifile(cm, tid, "m", "5")
        assert patch is not None
        written = patch["data"]["t.yaml"]
        assert _exporter_keys(written) == {"tenants": {tid: {"m": 5, "n": "2"}}}
        cm["data"]["t.yaml"] = written
        assert _own(cm, tid, "m") == ("t.yaml", "5")

    def test_new_key_already_holding_another_tenant_is_refused(self):
        cm = _cm(**{"_defaults.yaml": _DEFAULTS,
                    "tenant-x.yaml": _decl("other-t", cpu="1")})
        with pytest.raises(pc.ConfigMapShapeError, match="tenant-x.yaml"):
            pc.patch_multifile(cm, "tenant-x", "cpu", "6")

    @pytest.mark.parametrize("argv", [["--diff", "--json"], ["--diff", "--json=x"]],
                             ids=["root-not-mapping", "json-equals"])
    @mock.patch("patch_config.run_cmd")
    def test_cli_caller_errors_keep_rc_and_reason(self, mock_run, capsys, argv):
        """root 不是 mapping ⇒ configmap_shape；
        `--json=x` ⇒ bad_arguments。#3617：兩者 stdout 皆留空，由 stderr 區分。"""
        mock_run.return_value = json.dumps(
            {"data": {"_defaults.yaml": _DEFAULTS, "tx.yaml": "- a\n"}})
        with mock.patch("sys.argv", ["patch_config.py", "tx", "m", "1", *argv]):
            with pytest.raises(SystemExit) as exc:
                run_main()
        assert exc.value.code == 2
        out = capsys.readouterr()
        assert out.out == ""
        assert ("ERROR: ConfigMapShapeError: " if argv[-1] == "--json" else "ERROR: arguments rejected (usage above)") in out.err, out.err

    def test_json_help_is_rc_0_and_one_document(self, capsys):
        with mock.patch("sys.argv", ["patch_config.py", "--json", "-h"]):
            run_main()  # rc 0: no SystemExit (#3558: a Report, written by run())
        out = capsys.readouterr()
        assert json.loads(out.out)["status"] == "help"
        assert "usage" in out.err and "rejected" not in out.err

    def test_non_scalar_key_in_the_tenant_block_is_refused(self):
        cm = _two("tenants:\n  tenant-x:\n    ? [a]\n    : 1\n    cpu: '5'\n")
        with pytest.raises(pc.ConfigMapShapeError, match="non_scalar_key"):
            pc.tenant_block(cm, "tenant-x")

    def test_default_removes_a_value_that_reads_default(self):
        cm = _two("tenants:\n  tenant-x:\n    _state_maintenance: default\n")
        patch = pc.build_patch(cm, "multi-file", "tenant-x",
                               "_state_maintenance", "default")
        assert yaml.safe_load(patch["data"]["tenant-x.yaml"]) == {
            "tenants": {"tenant-x": {}}}

    @mock.patch("patch_config.run_cmd", return_value="[]")
    def test_kubectl_json_that_is_not_an_object_is_kubectl_failed(self, _run, capsys):
        with mock.patch("sys.argv", ["patch_config.py", "--diff", "--json",
                                     "tx", "m", "1"]):
            with pytest.raises(SystemExit) as exc:
                run_main()
        assert exc.value.code == 2
        out = capsys.readouterr()
        assert out.out == ""  # #3617: a caller error prints no document
        assert "ERROR: KubectlError: kubectl did not print JSON" in out.err, out.err
