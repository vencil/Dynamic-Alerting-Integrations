"""`scripts/ops/bench_synth_tenants.py` — benchmark.sh 的合成租戶部署／移除（ADR-207）。

測函式本身，以及 CLI 對一個會記住狀態的假叢集：PATH 上的假 `kubectl`
（Deployment 掛的切片清單、namespace 裡有哪些 ConfigMap）與假 `helm`
（`upgrade -f values.yaml` 把 Deployment 改掛 values 列的切片）。切片由
真的 `da-guard confd-split` 產生。另測 benchmark.sh 的 `--tenants` 參數檢查。
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from _platform_fs import symlink_or_skip  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "ops" / "bench_synth_tenants.py"
# Resolved on PATH, not passed bare (#2560, same as #2328): on Windows
# CreateProcess searches System32 before PATH, so a bare "bash" is WSL's.
_BASH = shutil.which("bash") or "bash"

_spec = importlib.util.spec_from_file_location("bench_synth_tenants", SCRIPT)
bst = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bst)


# ── pure functions ─────────────────────────────────────────────────────


def test_one_file_per_tenant_and_the_file_stem_is_the_tenant():
    carriers = bst.build_synth_carriers(3)
    assert sorted(carriers) == ["synth-0000.yaml", "synth-0001.yaml",
                                "synth-0002.yaml"]
    for key, text in carriers.items():
        doc = yaml.safe_load(text)
        assert list(doc) == ["tenants"]
        assert list(doc["tenants"]) == [key[:-len(".yaml")]]


def _deployment(*names, volume="config"):
    return {"spec": {"template": {"spec": {"volumes": [
        {"name": "config-decoded", "emptyDir": {}},
        {"name": volume, "projected": {"sources": [
            {"configMap": {"name": n}} for n in names]}}]}}}}


def test_mounted_shards_are_the_config_volume_sources_in_order():
    assert bst.mounted_shards(_deployment("b", "a")) == ["b", "a"]


def test_a_deployment_without_the_projected_config_volume_is_refused():
    with pytest.raises(bst.Refused, match="not deployed from ConfigMap shards"):
        bst.mounted_shards(_deployment("a", volume="other"))


def test_shard_difference_names_both_sides():
    assert bst.shard_difference(["a", "b"], ["a", "b"]) == ""
    diff = bst.shard_difference(["a", "x"], ["a", "y"])
    assert "mounted but not produced: x" in diff
    assert "produced but not mounted: y" in diff


# ── CLI against a fake cluster ─────────────────────────────────────────

_FAKE_KUBECTL = r'''
import json, sys
state_path = sys.argv[1]
argv = sys.argv[2:]
st = json.load(open(state_path, encoding="utf-8"))
st["log"].append(["kubectl", *argv])
def save():
    # "ro": answers from the state as it is and records nothing (the write
    # registry's row: the run's only write is the one under test).
    if st["fail"] != "ro":
        json.dump(st, open(state_path, "w", encoding="utf-8"))
if argv[:2] == ["get", "deployment"]:
    save()
    print(json.dumps({"spec": {"template": {"spec": {"volumes": [{"name": "config",
        "projected": {"sources": [{"configMap": {"name": n}} for n in st["mounted"]]}}]}}}}))
    sys.exit(0)
if argv[:2] == ["get", "configmap"]:
    save()
    names = [a for a in argv[2:] if not a.startswith("-") and a not in ("monitoring", "name")]
    for n in names:
        if n in st["cms"]:
            print("configmap/" + n)
    sys.exit(0)
if argv[0] == "apply":
    # What a recovery would have at the moment the write is asked for: the
    # state file the run was given, whole.
    import os
    probe = os.environ.get("BENCH_STATE_PROBE")
    if probe:
        try:
            st["state_at_apply"] = sorted(json.load(open(probe, encoding="utf-8")))
        except (OSError, ValueError):
            st["state_at_apply"] = None
    if st["fail"] == "apply":
        save(); print("simulated apiserver error", file=sys.stderr); sys.exit(1)
    import yaml
    path = argv[argv.index("-f") + 1]
    for doc in yaml.safe_load_all(open(path, encoding="utf-8")):
        if doc:
            st["cms"].append(doc["metadata"]["name"])
    st["cms"] = sorted(set(st["cms"]))
    save(); sys.exit(0)
if argv[:2] == ["delete", "configmap"]:
    if st["fail"] != "delete":
        names = [a for a in argv[2:] if not a.startswith("-") and a != "monitoring"]
        st["cms"] = [c for c in st["cms"] if c not in names]
    save(); sys.exit(0)
save()
print(f"error: the server doesn't have this: {argv}", file=sys.stderr)
sys.exit(1)
'''

_FAKE_HELM = r'''
import json, sys, yaml
state_path = sys.argv[1]
argv = sys.argv[2:]
st = json.load(open(state_path, encoding="utf-8"))
st["log"].append(["helm", *argv])
def save():
    if st["fail"] != "ro":
        json.dump(st, open(state_path, "w", encoding="utf-8"))
if argv[0] == "upgrade" and "--reuse-values" in argv:
    values = yaml.safe_load(open(argv[argv.index("-f") + 1], encoding="utf-8"))
    names = values["thresholdConfig"]["configMaps"]
    missing = [n for n in names if n not in st["cms"]]
    if missing and st["fail"] != "ro":
        save()
        print(f"Error: UPGRADE FAILED: pods not ready, missing {missing}", file=sys.stderr)
        sys.exit(1)
    if st["fail"] not in ("helm-noop", "ro"):
        st["mounted"] = names
    save(); sys.exit(0)
save()
sys.exit(1)
'''


def _split_names(config_dir: Path, out: Path) -> list[str]:
    proc = subprocess.run(
        [_BASH, str(REPO / "scripts" / "ops" / "configmap_assemble.sh"),
         str(config_dir), str(out)], capture_output=True, text=True, encoding="utf-8",
        timeout=600)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)["configmaps"]


@pytest.fixture
def cluster(tmp_path):
    """A conf.d tree deployed to a fake cluster; `run(...)` runs the CLI."""
    tree = tmp_path / "conf.d"
    tree.mkdir()
    (tree / "_defaults.yaml").write_text("defaults:\n  container_cpu: 80\n", encoding="utf-8")
    (tree / "tenant-x.yaml").write_text("tenants:\n  tenant-x:\n    container_cpu: '70'\n",
                                        encoding="utf-8")
    state = tmp_path / "cluster.json"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, impl in (("kubectl", _FAKE_KUBECTL), ("helm", _FAKE_HELM)):
        src = tmp_path / f"fake_{name}.py"
        src.write_text(impl, encoding="utf-8")
        shim = bin_dir / name
        shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{src}" "{state}" "$@"\n',
                        encoding="utf-8", newline="\n")
        shim.chmod(0o755)

    class Cluster:
        config_dir = tree
        state_file = tmp_path / "bench-state.json"

        def deploy_tree(self):
            names = _split_names(tree, tmp_path / "deployed")
            self.save({"mounted": names, "cms": sorted(names), "log": [], "fail": ""})
            return names

        def save(self, st):
            state.write_text(json.dumps(st), encoding="utf-8")

        def st(self):
            return json.loads(state.read_text(encoding="utf-8"))

        def fail(self, what):
            st = self.st()
            st["fail"] = what
            self.save(st)

        def writes(self):
            return [c for c in self.st()["log"]
                    if c[0] == "helm" or c[1] in ("apply", "delete", "patch")]

        bin = bin_dir

        def run(self, *args, path=None):
            env = dict(os.environ, BENCH_STATE_PROBE=str(self.state_file),
                       PATH=path or f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
            return subprocess.run([sys.executable, str(SCRIPT), *args],
                                  capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", env=env, timeout=600)

        def inject(self, n=3):
            return self.run("inject", "--config-dir", str(tree), "--tenants", str(n),
                            "--state-file", str(self.state_file))

        def cleanup(self):
            return self.run("cleanup", "--state-file", str(self.state_file))

    c = Cluster()
    c.deploy_tree()
    return c


_posix = pytest.mark.skipif(sys.platform == "win32", reason="POSIX kubectl/helm shims")


@_posix
def test_inject_rolls_out_shards_then_cleanup_rolls_the_original_back(cluster):
    """⛔ 修法還原（改回 patch ConfigMap `threshold-config`）時這支轉紅：假叢集
    沒有那個 ConfigMap，也不吃 patch；Deployment 只會經 helm 改掛切片。"""
    original = cluster.st()["mounted"]
    r = cluster.inject(3)
    assert r.returncode == 0, r.stderr
    mounted = cluster.st()["mounted"]
    assert mounted != original
    assert set(mounted) <= set(cluster.st()["cms"])
    assert not any(c[1] == "patch" for c in cluster.writes() if c[0] == "kubectl")
    helm = [c for c in cluster.writes() if c[0] == "helm"]
    assert len(helm) == 1 and "--reuse-values" in helm[0]
    state = json.loads(cluster.state_file.read_text(encoding="utf-8"))
    assert state["original"] == original and state["injected"] == mounted
    assert not (cluster.config_dir / "synth-0000.yaml").exists(), "the operator's tree was written"

    r = cluster.cleanup()
    assert r.returncode == 0, r.stderr
    assert cluster.st()["mounted"] == original
    assert cluster.st()["cms"] == sorted(original), "a synthetic shard was left behind"


@_posix
def test_inject_refuses_a_tree_the_cluster_does_not_run_and_touches_nothing(cluster):
    (cluster.config_dir / "tenant-y.yaml").write_text("tenants:\n  tenant-y: {}\n",
                                                      encoding="utf-8")
    r = cluster.inject(2)
    assert r.returncode == 1, r.stderr
    assert "does not serve" in r.stderr and "produced but not mounted" in r.stderr
    assert cluster.writes() == []
    assert not cluster.state_file.exists()


@_posix
def test_a_leftover_injection_is_refused_until_it_is_cleaned_up(cluster):
    assert cluster.inject(2).returncode == 0
    second = cluster.run("inject", "--config-dir", str(cluster.config_dir), "--tenants", "2",
                         "--state-file", str(cluster.state_file.parent / "second.json"))
    assert second.returncode == 1
    assert "mounted but not produced" in second.stderr


@_posix
def test_a_synth_file_already_in_the_tree_is_refused(cluster):
    (cluster.config_dir / "synth-0001.yaml").write_text("tenants:\n  other: {}\n",
                                                        encoding="utf-8")
    cluster.deploy_tree()
    r = cluster.inject(2)
    assert r.returncode == 1
    assert "synth-0001.yaml already exists" in r.stderr
    assert cluster.writes() == []


@_posix
@pytest.mark.parametrize("tenant", ["synth-0001", "synth-0042"])
def test_a_tree_that_already_declares_a_synth_tenant_is_refused(cluster, tenant):
    """已宣告 synth-*（不論和這次注入的名字撞不撞）＝起點已有合成負載，量出來
    的不是這次的 N 個。synth-0042 配 --tenants 2 不撞名，producer 不會拒絕。"""
    (cluster.config_dir / "thresholds.yaml").write_text(
        f"tenants:\n  {tenant}:\n    container_cpu: '1'\n", encoding="utf-8")
    cluster.deploy_tree()
    r = cluster.inject(2)
    assert r.returncode == 1, r.stderr
    assert "already declares synthetic tenants" in r.stderr
    assert f"{tenant} (in thresholds.yaml)" in r.stderr
    assert cluster.writes() == []
    assert not cluster.state_file.exists()


@_posix
def test_the_state_file_is_readable_by_the_operator_only(cluster):
    """state 裡有整份原始設定（路由、webhook URL）。"""
    assert cluster.inject(2).returncode == 0
    assert cluster.state_file.stat().st_mode & 0o777 == 0o600


@_posix
def test_without_helm_nothing_is_applied(cluster):
    """helm 要在第一個叢集寫入前找到；找不到就不留下新切片。"""
    (cluster.bin / "helm").unlink()
    r = cluster.run("inject", "--config-dir", str(cluster.config_dir), "--tenants", "2",
                    "--state-file", str(cluster.state_file), path=str(cluster.bin))
    assert r.returncode == 2, r.stderr
    assert "helm" in r.stderr
    assert cluster.writes() == []


@_posix
@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0,
                    reason="root ignores a directory's write bit: nothing to tell apart")
def test_a_read_only_config_dir_can_be_benchmarked(cluster):
    """複本沿用來源權限；0555 的樹在非 root 下會讓暫存根目錄寫不進 synth 檔。"""
    cluster.config_dir.chmod(0o555)
    try:
        r = cluster.inject(2)
    finally:
        cluster.config_dir.chmod(0o755)
    assert r.returncode == 0, r.stderr


@_posix
def test_cleanup_refuses_when_something_else_was_deployed_since(cluster, tmp_path):
    """注入後又部署了別的設定：照 state 還原會蓋掉它 ⇒ 拒絕、叢集不動、state 留著。"""
    assert cluster.inject(2).returncode == 0
    st = cluster.st()
    st["mounted"] = ["threshold-config-someone-elses"]
    st["log"] = []
    cluster.save(st)
    r = cluster.cleanup()
    assert r.returncode == 1, r.stderr
    assert "mounts neither the injected nor the original shards" in r.stderr
    assert cluster.writes() == []
    assert cluster.state_file.is_file()


@_posix
def test_cleanup_when_the_spec_already_names_the_original_still_rolls_out(cluster):
    """spec 已掛原切片不代表 rollout 完成（前一次清理的 --wait 可能逾時、舊 pod
    還掛著注入切片）：仍跑 helm --wait，不只刪切片就報 Restored。"""
    original = cluster.st()["mounted"]
    cluster.fail("helm-noop")
    assert cluster.inject(2).returncode == 1
    st = cluster.st()
    st["fail"], st["log"] = "", []
    cluster.save(st)
    r = cluster.cleanup()
    assert r.returncode == 0, r.stderr
    helm = [c for c in cluster.writes() if c[0] == "helm"]
    assert len(helm) == 1 and "--wait" in helm[0]
    assert cluster.st()["cms"] == sorted(original)


@_posix
def test_state_is_written_before_the_cluster_is_touched(cluster):
    """apply 一送出去就可能已生效；state 要在那之前寫好，trap 才知道要還原什麼。"""
    cluster.fail("apply")
    r = cluster.inject(2)
    assert r.returncode == 2
    assert "simulated apiserver error" in r.stderr
    # read when the apply was asked for, not after the run returned
    assert cluster.st()["state_at_apply"] == [
        "injected", "original", "original_configmaps_yaml", "original_values_yaml",
        "tenants"]
    state = json.loads(cluster.state_file.read_text(encoding="utf-8"))
    assert state["original"] == cluster.st()["mounted"]


@_posix
def test_cleanup_that_does_not_restore_the_mount_is_loud(cluster):
    """helm 回 rc 0 但 Deployment 沒改掛回原切片 ⇒ 回讀驗證要紅，也不刪切片。"""
    assert cluster.inject(2).returncode == 0
    injected = cluster.st()["mounted"]
    cluster.fail("helm-noop")
    r = cluster.cleanup()
    assert r.returncode == 1
    assert "does not mount the original shards" in r.stderr
    assert set(injected) <= set(cluster.st()["cms"])


@_posix
def test_cleanup_that_leaves_shards_behind_is_loud(cluster):
    assert cluster.inject(2).returncode == 0
    cluster.fail("delete")
    r = cluster.cleanup()
    assert r.returncode == 1
    assert "still in monitoring" in r.stderr


@_posix
def test_cleanup_puts_back_the_recorded_shards_after_they_were_collected(cluster):
    """垃圾回收可能已收走原切片：清理從 state 檔重新套用它們，不靠叢集裡還在。"""
    original = cluster.st()["mounted"]
    assert cluster.inject(2).returncode == 0
    st = cluster.st()
    st["cms"] = [c for c in st["cms"] if c not in original]
    cluster.save(st)
    r = cluster.cleanup()
    assert r.returncode == 0, r.stderr
    assert cluster.st()["mounted"] == original
    assert cluster.st()["cms"] == sorted(original)


@_posix
def test_an_unwritable_state_file_is_rc2_one_line_and_nothing_is_injected(cluster, tmp_path):
    """#3981: the state file is written before the cluster is touched, so a
    refused one stops the run before anything is deployed."""
    blocker = tmp_path / "a-file"
    blocker.write_text("x", encoding="utf-8")
    r = cluster.run("inject", "--config-dir", str(cluster.config_dir), "--tenants", "2",
                    "--state-file", str(blocker / "state.json"))
    assert r.returncode == 2, r.stderr
    assert "check the value given to --state-file" in r.stderr
    assert "Traceback" not in r.stderr
    assert cluster.writes() == []


@_posix
def test_a_state_file_on_stdout_is_refused_and_nothing_is_injected(cluster):
    """#3981: `-` is stdout to the operator entry; `cleanup` could never read
    the state back, so it is refused before the cluster is touched."""
    r = cluster.run("inject", "--config-dir", str(cluster.config_dir), "--tenants", "2",
                    "--state-file", "-")
    assert r.returncode == 2, r.stderr
    assert "--state-file" in r.stderr and "standard output" in r.stderr
    assert cluster.writes() == []


@_posix
@pytest.mark.parametrize("n", ["0", "-1", str(bst.MAX_TENANTS + 1)])
def test_inject_rejects_a_tenant_count_out_of_range(cluster, n):
    r = cluster.inject(n)
    assert r.returncode == 2
    assert "--tenants" in r.stderr
    assert cluster.st()["log"] == []


@_posix
@pytest.mark.parametrize("n", ["010", "08", "0", "abc"])
def test_benchmark_sh_rejects_tenants_that_are_not_a_plain_positive_number(
        tmp_path, n):
    """前導 0 會被 bash 算術當成八進位。"""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    shim = bin_dir / "kubectl"
    shim.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8", newline="\n")
    shim.chmod(0o755)
    env = dict(os.environ, PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    r = subprocess.run([_BASH, str(REPO / "scripts" / "benchmark.sh"),
                        "--tenants", n], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       env=env, timeout=60)
    assert r.returncode == 1
    assert "--tenants must be" in r.stderr


@_posix
@pytest.mark.parametrize("absolute", [False, True], ids=["relative", "absolute"])
def test_a_link_out_of_the_tree_is_refused_and_nothing_is_deployed(cluster, tmp_path,
                                                                   absolute):
    """目標不在複本裡的 symlink：兩次切片之間它可能被改，比對過的不等於部署的（rc 2）。"""
    outside = tmp_path / "outside.yaml"
    outside.write_text("tenants:\n  tenant-o: {}\n", encoding="utf-8")
    symlink_or_skip(str(outside) if absolute else "../outside.yaml",
                    cluster.config_dir / "linked.yaml")
    if absolute:
        cluster.deploy_tree()
    r = cluster.inject(2)
    assert r.returncode == 2, r.stderr
    assert "linked.yaml (" + ("absolute" if absolute else "leaves the tree") in r.stderr
    assert cluster.writes() == []
    assert not cluster.state_file.exists()


@_posix
def test_a_link_inside_the_tree_is_copied_as_a_link(cluster):
    """樹內的相對 link（目標在 walk 不讀的 `.` 目錄）照常：複本裡它仍解得到。"""
    (cluster.config_dir / ".src").mkdir()
    (cluster.config_dir / ".src" / "real.yaml").write_text(
        "tenants:\n  tenant-r: {}\n", encoding="utf-8")
    symlink_or_skip(".src/real.yaml", cluster.config_dir / "alias.yaml")
    cluster.deploy_tree()
    r = cluster.inject(2)
    assert r.returncode == 0, r.stderr


@_posix
def test_an_upgrade_that_does_not_mount_the_injected_shards_is_loud(cluster):
    """helm 回 rc 0 但 Deployment 仍掛原切片 ⇒ 不能報 Injected；state 已寫，清理還做得到。"""
    cluster.fail("helm-noop")
    r = cluster.inject(2)
    assert r.returncode == 1, r.stderr
    assert "does not mount the injected shards" in r.stderr
    assert "Injected" not in r.stdout
    assert cluster.state_file.is_file()


@_posix
@pytest.mark.parametrize("name", ["events.pipe", "pipe.yaml"])
def test_a_fifo_in_the_tree_is_refused(cluster, name):
    """FIFO 複製不了；替身（略過或換成 link）都是在猜 confd-split 怎麼判它的名字。
    一律拒絕（rc 2），不論名字像不像設定檔。"""
    if not hasattr(os, "mkfifo"):
        pytest.skip("no mkfifo")
    os.mkfifo(cluster.config_dir / name)
    r = cluster.inject(2)
    assert r.returncode == 2, r.stderr
    assert "not a regular file" in r.stderr and name in r.stderr
    assert "Traceback" not in r.stderr
    assert cluster.writes() == []


@_posix
def test_both_shard_sets_come_from_one_snapshot(cluster, monkeypatch):
    """原切片比對過後才改 --config-dir：部署的注入切片仍出自比對過的那份。
    ⛔ 修法還原（注入樹另從 --config-dir 複製）時 tenant-late 會進入部署內容。"""
    monkeypatch.setenv("DA_GUARD_BINARY", os.environ.get("DA_GUARD_BINARY", ""))
    original = cluster.st()["mounted"]
    real_split = bst.split
    deployed = []

    def split_then_edit(tree, out_dir):
        out = real_split(tree, out_dir)
        (cluster.config_dir / "tenant-late.yaml").write_text(
            "tenants:\n  tenant-late: {}\n", encoding="utf-8")
        return out

    monkeypatch.setattr(bst, "split", split_then_edit)
    monkeypatch.setattr(bst, "live_shards", lambda: original)
    monkeypatch.setattr(bst, "deploy", lambda d: deployed.append(
        (d / "configmaps.yaml").read_text(encoding="utf-8")))
    bst.cmd_inject(cluster.config_dir, 2, cluster.state_file)
    assert len(deployed) == 1
    assert "synth-0001" in deployed[0]
    assert "tenant-late" not in deployed[0]


def _prom_synth_seen(tmp_path, answer, n, since):
    """benchmark.sh's prom_query + prom_synth_seen, run against a stand-in
    curl that records the query and prints *answer*."""
    text = (REPO / "scripts" / "benchmark.sh").read_text(encoding="utf-8")
    start = text.index("prom_query() {")
    end = text.index("\n}\n", text.index("prom_synth_seen() {")) + 3
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (tmp_path / "answer.json").write_text(json.dumps(answer), encoding="utf-8")
    curl = bin_dir / "curl"
    body = (f'cat "{tmp_path}/answer.json"\n' if answer is not None
            else "exit 7\n")  # curl's "failed to connect": no output
    curl.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{tmp_path}/args"\n' + body,
                    encoding="utf-8", newline="\n")
    curl.chmod(0o755)
    # benchmark.sh's own shell options: under pipefail a failed curl fails
    # the pipeline, and under errexit an unhandled failure ends the script
    opts = next(line for line in text.splitlines() if line.startswith("set -"))
    consts = "\n".join(line for line in text.splitlines()
                       if line.startswith(("EXPORTER_JOB=", "EXPORTER_NS=")))
    script = (opts + "\n" + consts + "\n" + text[start:end]
              + f'\nprom_synth_seen {n} {since}\n'
              + f'synth_seen_query {since} > "{tmp_path}/query"\n')
    env = dict(os.environ, PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    r = subprocess.run([_BASH, "-c", script], capture_output=True, text=True,
                       encoding="utf-8", env=env, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip(), (tmp_path / "args").read_text(encoding="utf-8")


def _query(tmp_path) -> str:
    """synth_seen_query's own output for the run above."""
    return (tmp_path / "query").read_text(encoding="utf-8")


#: An inject start in epoch nanoseconds, as benchmark.sh passes it.
_NS = 1765526400000000000


def _tenants(*names):
    return {"status": "success", "data": {"resultType": "vector", "result": [
        {"metric": {"tenant": t}, "value": [0, "1"]} for t in names]}}


@_posix
def test_latency_waits_for_this_runs_tenants_by_name(tmp_path):
    """數的是 synth-0000..N-1 這幾個名字；別的 synth-* 不算（CodeRabbit #4716）。"""
    for sub, names, want in (("a", ("synth-0000", "synth-0042"), "1"),
                             ("b", ("synth-0000", "synth-0001"), "2")):
        (tmp_path / sub).mkdir()
        seen, _ = _prom_synth_seen(tmp_path / sub, _tenants(*names), 2, _NS)
        assert seen == want, names


@_posix
def test_latency_probe_sends_the_query_synth_seen_query_builds(tmp_path):
    """prom_synth_seen asks Prometheus exactly synth_seen_query's query; what
    that query counts (samples after the inject, from the injected exporter
    only) is evaluated by promtool in tests/ops/test_benchmark_synth_seen.py."""
    _, args = _prom_synth_seen(tmp_path, _tenants(), 2, 1765526400123456789)
    assert f"query={_query(tmp_path)}\n" in args, args
    assert "> 1765526400.123456789)" in _query(tmp_path)


@_posix
def test_latency_probe_reads_an_unreachable_prometheus_as_none_seen(tmp_path):
    seen, _ = _prom_synth_seen(tmp_path, None, 2, _NS)
    assert seen == "0"


@_posix
def test_latency_probe_reads_a_malformed_answer_as_none_seen(tmp_path):
    seen, _ = _prom_synth_seen(tmp_path, "not json", 2, _NS)
    assert seen == "0"
