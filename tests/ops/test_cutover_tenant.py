"""pytest style tests for cutover_tenant.py — Shadow Monitoring one-command cutover."""

import errno
import json
import os
import subprocess
import sys
import tempfile
from unittest import mock

import pytest

import cutover_tenant as ct
from _kubectl_fake import install as install_kubectl  # (#3539)

# #4227: step 2 writes conf.d through the real da-guard (`_lib_confedit`).
pytestmark = pytest.mark.usefixtures("da_guard_env")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def _readiness(ready=True, clean=5, tenant="t1"):
    """A parsed cutover-readiness.json, as `validate --auto-detect-convergence`
    writes it (#4227: `_lib_shadow_report.READINESS_FIELDS`)."""
    return {
        "ready": ready,
        "timestamp": "2026-03-07T12:00:00Z",
        "tenant": tenant,
        "round_count": 10,
        "stability_window": 5,
        "clean_rounds": clean,
        "last_round": {},
        "recommendation": "Safe to cutover" if ready else "Not ready",
    }


#: The tenant's own file, and the root platform file: `tenants:` there is
#: the platform's per-tenant default, which the tenant's file overrides.
_TENANT_FILE = 'tenants:\n  {t}:\n    mysql_connections: "70"  # the tenant\'s own\n'
_PLATFORM_FILE = ("defaults:\n  mysql_connections: 80\n"
                  "tenants:\n  {t}:\n    _routing_migrated: shadow\n")


def _confd(tmp_path, tenant="t1", files=None):
    """A conf.d root: *files* (rel → text), by default the root platform
    file and *tenant*'s own file."""
    root = tmp_path / "conf.d"
    root.mkdir()
    if files is None:
        files = {"_defaults.yaml": _PLATFORM_FILE.format(t=tenant),
                 f"team/{tenant}.yaml": _TENANT_FILE.format(t=tenant)}
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    return root


def _snapshot(root):
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in sorted(root.rglob("*")) if p.is_file()}


def _served_state(root, rel, tenant):
    """*tenant*'s `_routing_migrated` in *rel*, as parse-tree reads it back."""
    import _lib_parse_cache
    data = _lib_parse_cache.ConfdReader(root).read(rel)
    return data["tenants"][tenant].get("_routing_migrated")


# ---------------------------------------------------------------------------
# TestLoadCutoverReadiness
# ---------------------------------------------------------------------------

class TestLoadCutoverReadiness:
    """load_cutover_readiness() tests。"""

    def test_valid_json(self):
        """有效內容正確載入。"""
        data = ct.load_cutover_readiness(_readiness())
        assert data["ready"]
        assert data["clean_rounds"] == 5

    def test_another_tenants_readiness_is_a_caller_error(self, tmp_path):
        """#4227 review: the readiness names its tenant; one tenant's
        readiness cut another over. --force does not override it."""
        report = ct.apply_cutover(_readiness(tenant="t1"), "t2", "http://prom:9090",
                                  config_dir=str(_confd(tmp_path, "t2")),
                                  dry_run=True, force=True)
        assert (report["failed_step"], report["caller_error"]) == ("load_readiness", True)
        assert "tenant 't1'" in report["message"]

    def test_ready_must_be_a_boolean(self):
        with pytest.raises(ValueError, match="'ready' is not a boolean"):
            ct.load_cutover_readiness(_readiness() | {"ready": "false"})

    def test_a_readiness_of_the_numeric_comparison_is_refused(self):
        """#4227: the fields the numeric comparison wrote are not these."""
        with pytest.raises(ValueError, match="Missing required fields"):
            ct.load_cutover_readiness({
                "ready": True, "timestamp": "t", "convergence_percentage": 100.0,
                "converged_count": 1, "total_pairs": 1})

    def test_not_ready(self):
        """未準備好的狀態正確解析。"""
        data = ct.load_cutover_readiness(_readiness(ready=False, clean=2))
        assert not data["ready"]

    def test_missing_fields(self):
        """缺失必要欄位拋出 ValueError。"""
        with pytest.raises(ValueError) as exc_info:
            ct.load_cutover_readiness({"ready": True})
        assert "Missing required fields" in str(exc_info.value)


class TestReadinessFileIsReadByTheLib:
    """#3445: --readiness-json 的路徑與內容由 `_lib_input.document` 判，
    任何步驟執行前就以 caller error（點名旗標與路徑）結束——不是 traceback，
    也不是 report 裡的一個失敗步驟。三種壞內容的 CLI 列在
    tests/shared/test_caller_paths.py（由 decode 宣告自動生成）。"""

    @pytest.mark.parametrize("content, detail", [
        (b"not json", "not valid JSON: Expecting value: line 1 column 1 (char 0)"),
        (b"[]", "the top level is not a mapping (got a list)"),
    ])
    def test_content_it_cannot_read_is_named(self, tmp_path, monkeypatch, content, detail):
        from _lib_exitcodes import CallerError
        path = tmp_path / "r.json"
        path.write_bytes(content)
        monkeypatch.setattr("sys.argv", ["cutover", "--readiness-json", str(path),
                                         "--tenant", "t", "--dry-run",
                                         "--config-dir", str(_confd(tmp_path, "t"))])
        with mock.patch("cutover_tenant._run_kubectl") as kube:
            with pytest.raises(CallerError) as exc:
                ct.main()
        assert str(exc.value) == f"--readiness-json {path}: {detail}"
        kube.assert_not_called()

    def test_file_not_found(self, monkeypatch, tmp_path):
        from _lib_exitcodes import CallerError
        monkeypatch.setattr("sys.argv", ["cutover", "--readiness-json", "/no/such/file.json",
                                         "--tenant", "t",
                                         "--config-dir", str(_confd(tmp_path, "t"))])
        with pytest.raises(CallerError) as exc:
            ct.main()
        assert exc.value.reason == "file_not_found"


class TestDryRunDoesNotJudgeTheEnv:
    """#3528 review: a dry run sends nothing, so an unusable $PROMETHEUS_URL
    may not stop it (it was rc 2); a real run is stopped, named."""

    def _run(self, tmp_path, monkeypatch, *extra):
        path = tmp_path / "r.json"
        path.write_text(json.dumps(_readiness()), encoding="utf-8")
        monkeypatch.setenv("PROMETHEUS_URL", "ftp://x")
        monkeypatch.setattr("sys.argv", ["cutover", "--readiness-json", str(path),
                                         "--tenant", "t1", "--config-dir",
                                         str(_confd(tmp_path)), *extra])
        seen = {}

        def fake_apply(**kwargs):
            seen.update(kwargs)
            return {"success": True, "steps": [], "failed_step": None}
        monkeypatch.setattr(ct, "apply_cutover", fake_apply)
        try:
            ct.main()
        except SystemExit:
            pass
        return seen

    def test_dry_run_with_an_unusable_env_runs(self, tmp_path, monkeypatch):
        seen = self._run(tmp_path, monkeypatch, "--dry-run")
        assert seen["prometheus_url"] == "ftp://x" and seen["dry_run"] is True

    def test_a_real_run_with_an_unusable_env_is_refused_by_name(self, tmp_path, monkeypatch):
        from _lib_exitcodes import CallerError
        with pytest.raises(CallerError) as exc:
            self._run(tmp_path, monkeypatch)
        assert "$PROMETHEUS_URL" in str(exc.value) and exc.value.reason == \
            "prometheus_url_unusable"


# ---------------------------------------------------------------------------
# TestRunKubectl
# ---------------------------------------------------------------------------

def _kubectl(monkeypatch, answer):
    """Every kubectl `_lib_kubectl.kubectl_run` starts is *answer*: a callable
    taking the argv (it starts with `kubectl`) that returns `(rc, stdout,
    stderr)` or raises what starting it raised. Returns the recorded argvs."""
    calls = []
    real = subprocess.run

    def fake(cmd, *args, **kw):
        if cmd[0] != "kubectl":   # #4227: da-guard (step 2's conf.d write) runs for real
            return real(cmd, *args, **kw)
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, *answer(cmd, **kw))
    install_kubectl(monkeypatch, fake)
    return calls


class TestRunKubectl:
    """_run_kubectl() tests。"""

    def test_dry_run(self):
        """Dry-run 模式返回 (dry-run) 消息。"""
        ok, msg = ct._run_kubectl(["get", "pods"], dry_run=True)
        assert ok
        assert msg == "(dry-run)"

    def test_success(self, monkeypatch):
        """成功執行返回 True 和輸出。"""
        calls = _kubectl(monkeypatch, lambda cmd, **kw: (0, "deleted\n", ""))
        ok, msg = ct._run_kubectl(["delete", "job", "shadow-monitor"])
        assert ok
        assert msg == "deleted"
        assert calls == [["kubectl", "delete", "job", "shadow-monitor"]]

    def test_failure(self, monkeypatch):
        """失敗執行返回 False 和錯誤訊息。"""
        _kubectl(monkeypatch, lambda cmd, **kw: (
            1, "", "Error from server (InternalError): etcdserver: request timed out"))
        ok, msg = ct._run_kubectl(["delete", "job", "shadow-monitor"])
        assert not ok
        assert "etcdserver" in msg
        assert not msg.startswith(ct.CALLER_ERROR_PREFIX)

    @pytest.mark.parametrize("stderr, said", [
        ("The connection to the server 127.0.0.1:6443 was refused - did you specify the right "
         "host or port?", "kubectl could not connect to the cluster"),
        ("Unable to connect to the server: dial tcp 10.0.0.1:6443: i/o timeout",
         "kubectl got no answer from the cluster (if the connection broke after the request "
         "was sent, the step may have been applied)"),
        ("error: You must be logged in to the server (Unauthorized)",
         "the cluster did not accept kubectl's credentials, or kubectl could not get them"),
        ("Error in configuration: context was not found for specified context: nosuch",
         "kubectl's configuration (kubeconfig) could not be used"),
        ('Error from server (Forbidden): jobs.batch "shadow-monitor" is forbidden: User "u" '
         'cannot delete resource "jobs" in API group "batch" in the namespace "monitoring"',
         "RBAC refused this identity"),
        ("error: The gcp auth plugin has been removed.",
         "kubectl got no answer from the cluster about this step"),
    ], ids=["refused", "dial", "401", "no-such-context", "403", "no-answer"])
    def test_the_callers_environment_is_a_caller_error(self, monkeypatch, stderr, said):
        """#4621：kubectl 跑了、但請求沒被叢集回答（連不上、憑證、RBAC）＝環境
        問題（caller-error，exit 2），不是 cutover 的失敗（以前 exit 1）。"""
        _kubectl(monkeypatch, lambda cmd, **kw: (
            1, "", 'E1206 23:27:36.317544    2493 memcache.go:381] "log"\n' + stderr))
        ok, msg = ct._run_kubectl(["delete", "job", "shadow-monitor"])
        assert not ok and msg.startswith(ct.CALLER_ERROR_PREFIX)
        assert msg == f"{ct.CALLER_ERROR_PREFIX}{said}: {stderr}"

    def test_an_unanswered_read_does_not_say_it_may_have_been_applied(self, monkeypatch):
        """#4640 review：「可能已套用」只對會改東西的步驟成立；讀取沒得到回答
        什麼都沒改。寫入步驟仍照說。"""
        stderr = "Unable to connect to the server: dial tcp 10.0.0.1:6443: i/o timeout"
        _kubectl(monkeypatch, lambda cmd, **kw: (1, "", stderr))
        ok, msg = ct._run_kubectl(["get", "job", "shadow-monitor"])
        assert not ok and msg.startswith(ct.CALLER_ERROR_PREFIX)
        assert "may have been applied" not in msg
        ok, msg = ct._run_kubectl(["delete", "job", "shadow-monitor"])
        assert "may have been applied" in msg

    @pytest.mark.parametrize("code", ["BadRequest", "Forbidden"])
    def test_a_refusal_the_cluster_gave_stays_a_cutover_failure(self, monkeypatch, code):
        """#4621 對照組：admission webhook 拒絕（400，或 Gatekeeper 的 403）是叢集
        的回答，仍是 exit 1；訊息是 kubectl 自己的整段（多行都在），控制字元
        換掉，client-go 的 log 不進訊息。"""
        _kubectl(monkeypatch, lambda cmd, **kw: (
            1, "", 'E1206 23:27:36.317544    2493 memcache.go:381] "log"\n'
                   f'Error from server ({code}): admission webhook "x" denied the request:\n'
                   "[c1] a\n[c2] no\x1b[2J"))
        ok, msg = ct._run_kubectl(["delete", "job", "shadow-monitor"])
        assert not ok and not msg.startswith(ct.CALLER_ERROR_PREFIX)
        assert msg == (f'Error from server ({code}): admission webhook "x" denied the request:\n'
                       "[c1] a\n[c2] no?[2J")

    @pytest.mark.parametrize("stderr", [
        'The Job "shadow-monitor" is invalid: spec.template: Invalid value: "x": immutable',
        "The request is invalid: spec: Required value",
    ], ids=["422-kind", "422-request"])
    def test_a_422_is_a_refusal_the_cluster_gave(self, monkeypatch, stderr):
        """#4640：kubectl 印 422 不加 `Error from server`（checkErr 的
        `The <Kind> "<name>" is invalid`／`The request is invalid`）；它仍是叢集
        的回答，exit 1——先前被當成「沒有回答」而 exit 2。"""
        _kubectl(monkeypatch, lambda cmd, **kw: (1, "", stderr + "\n"))
        ok, msg = ct._run_kubectl(["delete", "job", "shadow-monitor"])
        assert not ok and msg == stderr

    @pytest.mark.parametrize("stderr, rc", [
        ("The connection to the server 127.0.0.1:6443 was refused - did you specify the right "
         "host or port?", 2),
        ('Error from server (BadRequest): admission webhook "x" denied the request: no', 1),
    ], ids=["unreachable-2", "webhook-1"])
    def test_a_step_the_cluster_did_not_answer_is_exit_2(
            self, monkeypatch, tmp_path, capsys, stderr, rc):
        """#4621：停止 Job 時連不上——exit 2；叢集回答的
        拒絕維持 exit 1。"""
        _kubectl(monkeypatch, lambda cmd, **kw: (1, "", stderr))
        readiness = tmp_path / "ready.json"
        readiness.write_text(json.dumps(_readiness()), encoding="utf-8")
        confd = _confd(tmp_path)
        monkeypatch.setattr(sys, "argv", [
            "cutover_tenant.py", "--readiness-json", str(readiness), "--tenant", "t1",
            "--config-dir", str(confd), "--prometheus", "http://127.0.0.1:9"])
        with pytest.raises(SystemExit) as exc:
            ct.main()
        out, err = capsys.readouterr()
        assert exc.value.code == rc, err
        assert out == "" and "Cutover failed at step: Stop Shadow Monitor Job" in err
        assert "rollback" in err

    @pytest.mark.parametrize("raised, why", [
        (PermissionError(errno.EACCES, "Permission denied", "kubectl"), "cannot run kubectl"),
        (OSError(errno.ENOEXEC, "Exec format error", "kubectl"), "cannot run kubectl"),
        (FileNotFoundError(errno.ENOENT, "No such file or directory", "kubectl"),
         "cannot run kubectl"),
        (subprocess.TimeoutExpired(cmd="kubectl", timeout=30), "did not finish within 30s"),
    ], ids=["eacces", "enoexec", "enoent", "timeout"])
    def test_no_exit_status_is_a_caller_error(self, monkeypatch, raised, why):
        """#3539: kubectl 起不來（沒有執行權限、ENOEXEC、`#!` 直譯器不存在）或逾時
        ＝環境問題（caller-error，exit 2），訊息指名哪個指令。EACCES／ENOEXEC
        原本是未接的 OSError（traceback、`unexpected internal error`）。"""
        def boom(cmd, **kw):
            raise raised
        _kubectl(monkeypatch, boom)
        ok, msg = ct._run_kubectl(["delete", "job", "shadow-monitor"])
        assert not ok
        assert msg.startswith(ct.CALLER_ERROR_PREFIX)
        assert why in msg and "kubectl delete job shadow-monitor" in msg

    def test_a_kubectl_killed_by_a_signal_is_a_caller_error(self, monkeypatch):
        """Review of #3539: it gave no exit status of its own — exit 2, not a
        cutover finding (it was exit 1, "exit code -9") — and the words do
        not say it did not run: the step may have been sent."""
        _kubectl(monkeypatch, lambda cmd, **kw: (-9, "", ""))
        ok, msg = ct._run_kubectl(["delete", "job", "shadow-monitor"])
        assert not ok and msg.startswith(ct.CALLER_ERROR_PREFIX)
        assert msg.endswith("kubectl delete was killed by signal 9") and "did not run" not in msg

    def test_kubectl_not_on_path_is_a_caller_error(self, monkeypatch, tmp_path):
        monkeypatch.setenv("PATH", str(tmp_path))
        ok, msg = ct._run_kubectl(["get", "pods"])
        assert not ok
        assert msg.startswith(ct.CALLER_ERROR_PREFIX) and "kubectl is not available" in msg


class TestPartWayCutover:
    """#3539: kubectl 起不來不可報成功：結束碼 2，conf.d 不動；之後的步驟
    失敗時，報告指出完成了哪些步驟、停在哪一步。"""

    @staticmethod
    def _run(monkeypatch, tmp_path, confd, *extra):
        import _lib_exitcodes
        readiness = tmp_path / "ready.json"
        readiness.write_text(json.dumps(_readiness()), encoding="utf-8")
        monkeypatch.setattr(sys, "argv", [
            "cutover_tenant.py", "--readiness-json", str(readiness), "--tenant", "t1",
            "--config-dir", str(confd), "--prometheus", "http://127.0.0.1:9", *extra])
        return _lib_exitcodes.emit_result(ct.main())

    @pytest.mark.parametrize("raised", [
        PermissionError(errno.EACCES, "Permission denied", "kubectl"),
        OSError(errno.ENOEXEC, "Exec format error", "kubectl"),
        subprocess.TimeoutExpired(cmd="kubectl", timeout=30),
    ], ids=["eacces", "enoexec", "timeout"])
    def test_kubectl_that_cannot_start_is_exit_2_and_leaves_confd(
            self, monkeypatch, tmp_path, capsys, raised):
        def kubectl(cmd, **kw):
            raise raised
        _kubectl(monkeypatch, kubectl)
        confd = _confd(tmp_path)
        before = _snapshot(confd)
        with pytest.raises(SystemExit) as exc:
            self._run(monkeypatch, tmp_path, confd)
        err = capsys.readouterr().err
        assert exc.value.code == 2
        assert "Cutover failed at step: Stop Shadow Monitor Job" in err
        assert "Cutover steps completed" not in err
        assert _snapshot(confd) == before

    def test_a_later_failure_names_what_ran_and_has_printed_what_is_left(
            self, monkeypatch, tmp_path, capsys):
        """Prometheus 連不上時 conf.d 已經寫了，操作者仍要拿到路由指令。"""
        _kubectl(monkeypatch, lambda cmd, **kw: (0, "job deleted\n", ""))
        rc = self._run(monkeypatch, tmp_path, _confd(tmp_path), "--json-output")
        out, err = capsys.readouterr()
        assert rc == 2
        doc = json.loads(out)
        assert doc["success"] is False and doc["caller_error"] is True
        assert doc["steps_completed"] == [
            "Stop Shadow Monitor Job", "Set _routing_migrated: active in conf.d",
            ct.REMAINING_STEP]
        assert doc["failed_step"] == "Verify tenant health"
        assert "da-tools generate-routes" in err


# ---------------------------------------------------------------------------
# TestStepFunctions
# ---------------------------------------------------------------------------

class TestStepFunctions:
    """Individual step function tests。"""

    @mock.patch("cutover_tenant._run_kubectl", return_value=(True, "deleted"))
    def test_stop_shadow_job(self, mock_kube):
        """停止 shadow job 的步驟。"""
        ok, msg = ct.stop_shadow_job(namespace="monitoring")
        assert ok
        mock_kube.assert_called_once()
        args = mock_kube.call_args[0][0]
        assert "shadow-monitor" in args

    def test_stop_shadow_job_says_when_there_is_none(self, monkeypatch):
        """#5234：`--ignore-not-found` 什麼都不印 —— 照實說沒有東西可停。"""
        _kubectl(monkeypatch, lambda cmd, **kw: (0, "", ""))
        ok, msg = ct.stop_shadow_job(namespace="mon2")
        assert ok
        assert msg == "no Job named shadow-monitor in namespace mon2: nothing to stop"

    def test_verify_health_dry_run(self):
        """驗證健康狀態的 dry-run 模式。"""
        ok, msg = ct.verify_health("db-a", "http://localhost:9090",
                                   dry_run=True)
        assert ok
        assert msg == "(dry-run)"

    @staticmethod
    def _answer(monkeypatch, body, err=None):
        import _lib_prometheus
        monkeypatch.setattr(_lib_prometheus, "http_get_json",
                            lambda url, timeout=10: (body, err))

    def test_verify_health_counts(self, monkeypatch):
        self._answer(monkeypatch, {"status": "success", "data": {
            "resultType": "vector", "result": [{"metric": {}, "value": [1, "7"]}]}})
        assert ct.verify_health("t1", "http://prom:9090") == (
            True, "tenant=t1: 7 threshold metrics active")

    def test_verify_health_empty_vector_is_a_finding(self, monkeypatch):
        self._answer(monkeypatch, {"status": "success",
                                   "data": {"resultType": "vector", "result": []}})
        ok, msg = ct.verify_health("t1", "http://prom:9090")
        assert not ok and not msg.startswith(ct.CALLER_ERROR_PREFIX)

    @pytest.mark.parametrize("body, err", [
        (None, "connection refused"),
        ({"status": "error", "error": "bad_data"}, None),
        ({"status": "success", "data": None}, None),
        ({"status": "success", "data": {"resultType": "vector",
                                        "result": [{"metric": {}, "value": [1, "NaN"]}]}}, None),
    ], ids=["transport", "status-error", "data-null", "count-not-finite"])
    def test_verify_health_unanswered_is_caller_error(self, monkeypatch, body, err):
        """#3133: an answer that could not be read used to read as "no
        threshold metrics" — a cutover finding (exit 1) instead of exit 2."""
        self._answer(monkeypatch, body, err)
        ok, msg = ct.verify_health("t1", "http://prom:9090")
        assert not ok and msg.startswith(ct.CALLER_ERROR_PREFIX)


# ---------------------------------------------------------------------------
# TestApplyCutover
# ---------------------------------------------------------------------------

class TestApplyCutover:
    """apply_cutover() integration tests（第 3 步寫真的 tmp conf.d）。"""

    @mock.patch("cutover_tenant._run_kubectl", return_value=(True, "ok"))
    @mock.patch("cutover_tenant.verify_health", return_value=(True, "healthy"))
    def test_all_steps_succeed(self, _vh, kube, tmp_path):
        """所有步驟成功；kubectl 只跑第 1 步，不刪任何舊規則（#5234）。"""
        confd = _confd(tmp_path, "db-a")
        report = ct.apply_cutover(_readiness(tenant="db-a"), "db-a", "http://prom:9090",
                                  config_dir=str(confd))
        assert report["success"]
        assert report["steps_completed"] == [
            "Stop Shadow Monitor Job",
            "Set _routing_migrated: active in conf.d", ct.REMAINING_STEP,
            "Verify tenant health"]
        assert report["failed_step"] is None
        assert [c.args[0][:2] for c in kube.call_args_list] == [["delete", "job"]]
        assert _served_state(confd, "team/db-a.yaml", "db-a") == "active"

    def test_not_ready_without_force(self, tmp_path):
        """未準備好時不強制執行，conf.d 不動。"""
        confd = _confd(tmp_path, "db-a")
        before = _snapshot(confd)
        report = ct.apply_cutover(_readiness(ready=False, clean=2, tenant="db-a"), "db-a",
                                  "http://prom:9090", config_dir=str(confd))
        assert not report["success"]
        assert report["failed_step"] == "readiness_check"
        assert "--force" in report["message"]
        assert _snapshot(confd) == before

    @mock.patch("cutover_tenant._run_kubectl", return_value=(True, "ok"))
    @mock.patch("cutover_tenant.verify_health", return_value=(True, "ok"))
    def test_force_overrides_not_ready(self, _vh, _kube, tmp_path):
        """--force 覆蓋未準備好的檢查。"""
        report = ct.apply_cutover(_readiness(ready=False, clean=2, tenant="db-a"), "db-a",
                                  "http://prom:9090", config_dir=str(_confd(tmp_path, "db-a")),
                                  force=True)
        assert report["success"]

    @mock.patch("cutover_tenant._run_kubectl",
                return_value=(False, "permission denied"))
    def test_fails_at_first_step(self, _kube, tmp_path):
        """在第一步失敗：第 2 步沒跑，conf.d 不動。"""
        confd = _confd(tmp_path, "db-a")
        before = _snapshot(confd)
        report = ct.apply_cutover(_readiness(tenant="db-a"), "db-a", "http://prom:9090",
                                  config_dir=str(confd))
        assert not report["success"]
        assert report["steps_completed"] == []
        assert report["failed_step"] == "Stop Shadow Monitor Job"
        assert _snapshot(confd) == before

    def test_readiness_without_its_fields(self, tmp_path):
        """就緒檔缺欄位：caller error 類的 load_readiness 失敗（缺檔改由
        `TestReadinessFileIsReadByTheLib` 在步驟前判）。"""
        report = ct.apply_cutover({"ready": True}, "db-a", "http://prom:9090",
                                  config_dir=str(_confd(tmp_path, "db-a")))
        assert not report["success"]
        assert report["failed_step"] == "load_readiness"
        assert report["caller_error"]


# ---------------------------------------------------------------------------
# TestRoutingMigratedInConfd — step 2 (#4227)
# ---------------------------------------------------------------------------

def _cli(tmp_path, monkeypatch, confd, tenant="t1", *extra):
    """The CLI on *confd* (kubectl a fake that answers 0; Prometheus not
    queried: `verify_health` stubbed): (rc, stderr, kubectl argvs)."""
    import _lib_exitcodes
    ready = tmp_path / "ready.json"
    ready.write_text(json.dumps(_readiness(tenant=tenant)), encoding="utf-8")
    calls = _kubectl(monkeypatch, lambda cmd, **kw: (0, "ok\n", ""))
    monkeypatch.setattr(ct, "verify_health", lambda *a, **kw: (True, "healthy"))
    monkeypatch.setattr(sys, "argv", ["cutover_tenant.py", "--readiness-json", str(ready),
                                      "--tenant", tenant, "--config-dir", str(confd), *extra])
    try:
        rc = _lib_exitcodes.emit_result(ct.main())
    except SystemExit as exc:
        rc = exc.code
    return rc, calls


class TestRoutingMigratedInConfd:
    """第 3 步：`tenants.<t>._routing_migrated: active` 經 da-guard write 寫進宣告
    該租戶的那一個租戶檔；找不到檔、檔不只一個、被拒都是 rc 2 且什麼都不做。"""

    def test_written_into_the_tenants_own_file_and_read_back(self, tmp_path, monkeypatch,
                                                             capsys):
        confd = _confd(tmp_path)
        platform = (confd / "_defaults.yaml").read_bytes()
        rc, calls = _cli(tmp_path, monkeypatch, confd)
        err = capsys.readouterr().err
        assert rc == 0, err
        assert _served_state(confd, "team/t1.yaml", "t1") == "active"
        # the root platform file (its tenants.t1._routing_migrated: shadow) is
        # not changed: the tenant's own file overrides it
        assert (confd / "_defaults.yaml").read_bytes() == platform
        # da-guard's edit keeps what the edit does not touch (ADR-203 §4)
        assert "mysql_connections: \"70\"" in (confd / "team" / "t1.yaml").read_text()
        assert "# the tenant's own" in (confd / "team" / "t1.yaml").read_text()
        assert f"{confd}/team/t1.yaml: tenants.t1._routing_migrated: active written" in err
        assert [c[1:3] for c in calls] == [["delete", "job"]]

    def test_the_generator_reads_the_tenant_as_active(self, tmp_path, monkeypatch, capsys):
        """The merge the route generator makes (platform file first, the
        tenant's file over it) gives `active` after the write."""
        confd = _confd(tmp_path)
        from _grar_parse import load_tenant_tree
        assert "t1" not in load_tenant_tree(str(confd)).migrated_active
        rc, _ = _cli(tmp_path, monkeypatch, confd)
        assert rc == 0, capsys.readouterr().err
        assert "t1" in load_tenant_tree(str(confd)).migrated_active

    @pytest.mark.parametrize("value", ["active", '"active"', "'active'"])
    def test_already_active_is_unchanged_and_a_success(self, tmp_path, monkeypatch, capsys,
                                                       value):
        """Whatever the spelling of the string: nothing written (da-guard
        alone would rewrite a plain `active` as `"active"`)."""
        confd = _confd(tmp_path, files={
            "t1.yaml": f"tenants:\n  t1:\n    _routing_migrated: {value}\n"})
        before = _snapshot(confd)
        rc, _ = _cli(tmp_path, monkeypatch, confd)
        err = capsys.readouterr().err
        assert rc == 0, err
        assert "already active (unchanged)" in err
        assert _snapshot(confd) == before

    @pytest.mark.parametrize("files, words", [
        ({"other.yaml": "tenants:\n  t2: {}\n"}, "no tenant file declares tenant 't1'"),
        # a root platform file cannot declare a tenant
        ({"_defaults.yaml": "tenants:\n  t1:\n    _routing_migrated: shadow\n",
          "other.yaml": "tenants:\n  t2: {}\n"}, "no tenant file declares tenant 't1'"),
        ({"a.yaml": "tenants:\n  t1: {}\n", "b.yaml": "tenants:\n  t1: {}\n"},
         "tenant 't1' is declared in 2 files (a.yaml, b.yaml)"),
    ], ids=["undeclared", "only-in-the-platform-file", "declared-twice"])
    def test_no_one_file_to_write_is_rc_2_before_any_step(self, tmp_path, monkeypatch, capsys,
                                                         files, words):
        confd = _confd(tmp_path, files=files)
        before = _snapshot(confd)
        rc, calls = _cli(tmp_path, monkeypatch, confd)
        err = capsys.readouterr().err
        assert rc == 2, err
        assert "Cutover failed at step: locate_tenant_file" in err
        assert words in err and "nothing was written" in err
        assert calls == []                # no kubectl step ran
        assert _snapshot(confd) == before

    def test_a_write_da_guard_refuses_when_judged_is_rc_2_before_any_step(
            self, tmp_path, monkeypatch, capsys):
        """The file is found; da-guard refuses the write itself (tenants.t1
        an alias, not a mapping): named as the write's judgement, not as
        "locate the file", the file under --config-dir."""
        confd = _confd(tmp_path, files={"t1.yaml": 'tenants:\n  t0: &a {x: "1"}\n  t1: *a\n'})
        before = _snapshot(confd)
        rc, calls = _cli(tmp_path, monkeypatch, confd)
        err = capsys.readouterr().err
        assert rc == 2, err
        assert "Cutover failed at step: judge_confd_write" in err
        assert f"--config-dir {confd}: t1.yaml: da-guard write:" in err
        assert "edit_not_applicable" in err and "nothing was written" in err
        assert calls == [] and _snapshot(confd) == before

    @staticmethod
    def _change_the_tree_in_step_1(monkeypatch, confd, path="team/t1.yaml", text=None):
        """kubectl's first call (step 1) changes *path* under *confd*: the
        tree is no longer the one judged when step 2 writes."""
        def run(cmd, **kw):
            if cmd[1:3] == ["delete", "job"]:
                f = confd / path
                f.write_text(text if text is not None else f.read_text() + "# edited\n",
                             encoding="utf-8")
            return 0, "ok\n", ""
        return _kubectl(monkeypatch, run)

    def test_the_tree_changed_after_its_judgement_is_rc_2_with_the_steps_run(
            self, tmp_path, monkeypatch, capsys):
        """A real change (no fake da-guard): da-guard refuses the write
        (tree_changed, `InputChanged`, a BaseException). The step fails as a
        caller error and the report still names the steps already run."""
        import _lib_exitcodes
        confd = _confd(tmp_path)
        ready = tmp_path / "ready.json"
        ready.write_text(json.dumps(_readiness(tenant="t1")), encoding="utf-8")
        self._change_the_tree_in_step_1(monkeypatch, confd)
        monkeypatch.setattr(ct, "verify_health", lambda *a, **kw: (True, "healthy"))
        monkeypatch.setattr(sys, "argv", [
            "cutover_tenant.py", "--readiness-json", str(ready), "--tenant", "t1",
            "--config-dir", str(confd), "--json-output"])
        rc = _lib_exitcodes.emit_result(ct.main())
        out, err = capsys.readouterr()
        assert rc == 2, err
        assert "Cutover failed at step: Set _routing_migrated: active in conf.d" in err
        assert "changed after it was judged" in err and "nothing was written" in err
        doc = json.loads(out)
        assert doc["caller_error"] is True
        assert doc["steps_completed"] == ["Stop Shadow Monitor Job"]
        assert "_routing_migrated" not in (confd / "team" / "t1.yaml").read_text()

    def test_already_active_then_changed_is_not_reported_as_active(
            self, tmp_path, monkeypatch, capsys):
        """Judged `active` (no write planned), then set back to shadow while
        step 1 ran: not a success "already active" — the judgement is
        confirmed against the tree before it is trusted."""
        confd = _confd(tmp_path, files={
            "t1.yaml": "tenants:\n  t1:\n    _routing_migrated: active\n"})
        self._change_the_tree_in_step_1(
            monkeypatch, confd, "t1.yaml", "tenants:\n  t1:\n    _routing_migrated: shadow\n")
        import _lib_exitcodes
        ready = tmp_path / "ready.json"
        ready.write_text(json.dumps(_readiness(tenant="t1")), encoding="utf-8")
        monkeypatch.setattr(ct, "verify_health", lambda *a, **kw: (True, "healthy"))
        monkeypatch.setattr(sys, "argv", [
            "cutover_tenant.py", "--readiness-json", str(ready), "--tenant", "t1",
            "--config-dir", str(confd)])
        with pytest.raises(SystemExit) as exc:
            _lib_exitcodes.emit_result(ct.main())
        err = capsys.readouterr().err
        assert exc.value.code == 2, err
        assert "already active" not in err
        assert "changed after it was judged" in err

    def test_a_tenant_set_parse_tree_cannot_close_is_rc_2(self, tmp_path, monkeypatch, capsys):
        """A path parse-tree cannot read may declare the tenant too (the
        exporter would refuse the duplicate): not one file, so nothing."""
        import _lib_parse_cache
        from _lib_parse_tree import FileUnreadable
        confd = _confd(tmp_path)
        before = _snapshot(confd)
        monkeypatch.setattr(_lib_parse_cache, "declared_tenants", lambda reader: (
            {"t1": ["team/t1.yaml"]}, [FileUnreadable("other.yaml", "read_failure", "denied")]))
        rc, calls = _cli(tmp_path, monkeypatch, confd)
        err = capsys.readouterr().err
        assert rc == 2, err
        assert "cannot tell which file declares tenant 't1'" in err
        assert "other.yaml (read_failure)" in err
        assert calls == [] and _snapshot(confd) == before

    def test_a_refusal_of_the_real_write_is_rc_2_named(self, tmp_path, monkeypatch, capsys):
        """The judgement before the steps passed, the write itself refused
        (the tree changed in between, say): rc 2, the file named."""
        import _lib_confedit
        confd = _confd(tmp_path)
        real = _lib_confedit.edit

        def edit(root, rel, ops, *, dry_run=False, **kw):
            if dry_run:
                return real(root, rel, ops, dry_run=True, **kw)
            raise _lib_confedit.EditRefused({"path": rel, "status": "refused",
                                             "reason": "edit_not_applicable",
                                             "message": "op 0 (set): no"})
        monkeypatch.setattr(_lib_confedit, "edit", edit)
        rc, calls = _cli(tmp_path, monkeypatch, confd, "t1", "--json-output")
        out, err = capsys.readouterr()
        assert rc == 2, err
        assert "Cutover failed at step: Set _routing_migrated: active in conf.d" in err
        assert "team/t1.yaml: da-guard write:" in err and "edit_not_applicable" in err
        doc = json.loads(out)
        assert doc["caller_error"] is True
        assert doc["steps_completed"] == ["Stop Shadow Monitor Job"]

    def test_dry_run_writes_nothing_and_names_the_file(self, tmp_path, monkeypatch, capsys):
        confd = _confd(tmp_path)
        before = _snapshot(confd)
        rc, calls = _cli(tmp_path, monkeypatch, confd, "t1", "--dry-run")
        err = capsys.readouterr().err
        assert rc == 0, err
        assert _snapshot(confd) == before
        assert (f"[dry-run] would write {confd}/team/t1.yaml: "
                "tenants.t1._routing_migrated: active") in err
        assert calls == []

    def test_the_step_alone_in_a_dry_run_writes_nothing(self, tmp_path, capsys):
        """`mark_routing_migrated` without the judgement before the steps
        (a library caller): a dry run is judged now, nothing written."""
        confd = _confd(tmp_path)
        before = _snapshot(confd)
        ok, msg = ct.mark_routing_migrated(str(confd), "team/t1.yaml", "t1", dry_run=True)
        assert (ok, msg) == (True, "(dry-run)")
        assert "would write" in capsys.readouterr().err
        assert _snapshot(confd) == before

    def test_the_remaining_steps_put_the_old_rules_last(self, tmp_path, monkeypatch, capsys):
        confd = _confd(tmp_path)
        rc, _ = _cli(tmp_path, monkeypatch, confd, "t1", "--namespace", "mon2")
        err = capsys.readouterr().err
        assert rc == 0, err
        assert (f"da-tools generate-routes --config-dir {confd} --apply --namespace mon2"
                in err)
        assert "--output-configmap" in err and "migrated-alerts-shadow" in err
        # #5234: routes, then the check, and only then the old rules
        assert (err.index("a. Re-generate") < err.index("b. Check that")
                < err.index("c. Only then remove the old rules of tenant t1"))
        # the end of the run says the routes are not switched yet
        assert "still go to migrated-alerts-shadow until the routes are re-generated" in err

    def test_the_remaining_steps_quote_a_path_for_the_shell(self, tmp_path, monkeypatch, capsys):
        import shlex
        base = tmp_path / "with space $HOME"
        base.mkdir()
        confd = _confd(base)
        rc, _ = _cli(tmp_path, monkeypatch, confd)
        err = capsys.readouterr().err
        assert rc == 0, err
        line = next(l for l in err.splitlines() if "--apply --namespace" in l)
        assert shlex.split(line.strip())[:4] == ["da-tools", "generate-routes",
                                                 "--config-dir", str(confd)]

    def test_config_dir_is_required(self, tmp_path, monkeypatch, capsys):
        ready = tmp_path / "ready.json"
        ready.write_text(json.dumps(_readiness()), encoding="utf-8")
        monkeypatch.setattr(sys, "argv", ["cutover_tenant.py", "--readiness-json", str(ready),
                                          "--tenant", "t1", "--dry-run"])
        with pytest.raises(SystemExit) as exc:
            ct.main()
        assert exc.value.code == 2
        assert "--config-dir" in capsys.readouterr().err

    def test_an_empty_config_dir_is_refused_naming_the_flag(self, tmp_path, monkeypatch):
        from _lib_exitcodes import CallerError
        confd = _confd(tmp_path, files={})
        with pytest.raises(CallerError) as exc:
            _cli(tmp_path, monkeypatch, confd, "t1", "--dry-run")
        assert "--config-dir" in str(exc.value)


# ---------------------------------------------------------------------------
# TestCLI
# ---------------------------------------------------------------------------

class TestCLI:
    """CLI argument parsing tests。"""

    def test_parser_required_args(self, monkeypatch):
        """必要引數正確解析；--prometheus 未設 env 時 fallback localhost（byte-identical）。"""
        # #3528: $PROMETHEUS_URL is no longer the argparse default; main()
        # resolves it with `_lib_io.prometheus_url` where it is used, so the
        # URL cutover sends to is prometheus_url(args.prometheus).
        monkeypatch.delenv("PROMETHEUS_URL", raising=False)
        parser = ct.build_parser()
        args = parser.parse_args([
            "--readiness-json", "r.json",
            "--tenant", "db-a",
            "--config-dir", "conf.d",
        ])
        assert args.readiness_json == "r.json"
        assert args.tenant == "db-a"
        assert args.config_dir == "conf.d"
        assert args.prometheus is None
        assert ct.prometheus_url(args.prometheus) == "http://localhost:9090"
        assert not args.dry_run
        assert not args.force

    def test_parser_prometheus_env_fallback(self, monkeypatch):
        """--prometheus 省略時讀 $PROMETHEUS_URL（README §6.1 全域 fallback）。"""
        monkeypatch.setenv("PROMETHEUS_URL", "http://test:1234")
        parser = ct.build_parser()
        args = parser.parse_args([
            "--readiness-json", "r.json",
            "--tenant", "db-a",
            "--config-dir", "conf.d",
        ])
        assert ct.prometheus_url(args.prometheus) == "http://test:1234"

    def test_parser_prometheus_flag_overrides_env(self, monkeypatch):
        """顯式 --prometheus 蓋過 $PROMETHEUS_URL。"""
        monkeypatch.setenv("PROMETHEUS_URL", "http://test:1234")
        parser = ct.build_parser()
        args = parser.parse_args([
            "--readiness-json", "r.json",
            "--tenant", "db-a",
            "--config-dir", "conf.d",
            "--prometheus", "http://cli:9099",
        ])
        assert args.prometheus == "http://cli:9099"

    def test_parser_all_flags(self):
        """所有旗標正確解析。"""
        parser = ct.build_parser()
        args = parser.parse_args([
            "--readiness-json", "r.json",
            "--tenant", "db-b",
            "--config-dir", "conf.d",
            "--prometheus", "http://prom:9090",
            "--namespace", "custom-ns",
            "--dry-run",
            "--force",
            "--json-output",
        ])
        assert args.dry_run
        assert args.force
        assert args.json_output
        assert args.namespace == "custom-ns"

    def test_parser_missing_required(self):
        """缺失必要引數時退出。"""
        parser = ct.build_parser()
        with pytest.raises(SystemExit):
            parser.parse_args([])


# ---------------------------------------------------------------------------
# TestEntrypointIntegration
# ---------------------------------------------------------------------------

class TestEntrypointIntegration:
    """Verify cutover is registered in da-tools entrypoint。"""

    def test_command_map_has_cutover(self):
        """entrypoint.py 中包含 cutover 命令。"""
        ep_path = os.path.join(
            os.path.dirname(__file__), "..", "components",
            "da-tools", "app", "entrypoint.py",
        )
        if not os.path.isfile(ep_path):
            pytest.skip("entrypoint.py not found")
        with open(ep_path, encoding="utf-8") as fh:
            content = fh.read()
        assert '"cutover"' in content
        assert "cutover_tenant.py" in content

    def test_prometheus_flag_declares_its_env_fallback(self):
        """#3528：--prometheus 可省略（$PROMETHEUS_URL 後備）由 parser 自己宣告
        （add_prometheus_arg 標在 action 上），不再靠 entrypoint 的 PROMETHEUS_COMMANDS。"""
        action = next(a for a in ct.build_parser()._actions
                      if "--prometheus" in a.option_strings)
        assert action.env_fallback == "PROMETHEUS_URL" and not action.required
