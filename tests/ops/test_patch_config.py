#!/usr/bin/env python3
"""test_patch_config.py — patch-config 是本機 conf.d 編輯器（#4477，ADR-207 §決策 第 8 項）。

驗證：
  1. 檔案的選定：宣告該租戶的那一個租戶檔（子目錄也算）；兩個檔宣告、或
     讀不了的檔可能宣告 → 拒收、不寫；沒有檔宣告 → 根目錄新建 `<tenant>.yaml`
  2. 三態語意：自訂值、`default` 刪 key（區塊保留）、`disable`
  3. `--diff` 只預覽：檔案位元組不變；`changed` 與真寫一致
  4. 寫入由 da-guard 判：拒收（例如退役的 key）→ rc 2、原檔不變
  5. CLI：不需要 kubectl；`--json` 文件的欄位；錯誤一律 rc 2、stdout 空
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import patch_config as pc  # noqa: E402

_REPO = Path(__file__).resolve().parents[2]
_TOOL = _REPO / "scripts" / "tools" / "ops" / "patch_config.py"
_DEFAULTS = _REPO / "components" / "threshold-exporter" / "config" / "conf.d" / "_defaults.yaml"
KEY = "mysql_connection_usage_percent"


def _tree(tmp_path, files):
    """A conf.d: the repo's example `_defaults.yaml` plus *files* (rel → text)."""
    root = tmp_path / "conf.d"
    root.mkdir()
    shutil.copy(_DEFAULTS, root / "_defaults.yaml")
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


def _snapshot(root):
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in sorted(root.rglob("*")) if p.is_file()}


def _run(root, *argv, path=None):
    env = dict(os.environ)
    if path is not None:
        env["PATH"] = path
    return subprocess.run([sys.executable, str(_TOOL), "--config-dir", str(root), *argv],
                          capture_output=True, text=True, encoding="utf-8", env=env,
                          timeout=120)


def _json(root, *argv):
    r = _run(root, "--json", *argv)
    assert r.returncode == 0, r.stdout + r.stderr
    return json.loads(r.stdout)


@pytest.fixture(autouse=True)
def _da_guard(da_guard_env):
    """Every test here runs the real da-guard (ADR-203 §2: it writes)."""


# ── 1. 哪個檔 ────────────────────────────────────────────────────────


class TestWhichFile:

    def test_the_file_that_declares_the_tenant_is_patched_in_place(self, tmp_path):
        root = _tree(tmp_path, {"team.yaml": f"tenants:\n  db-a:\n    {KEY}: 70\n"})
        doc = _json(root, "db-a", KEY, "80")
        assert (doc["file"], doc["status"], doc["written"]) == ("team.yaml", "applied", True)
        assert (root / "team.yaml").read_text() == f'tenants:\n  db-a:\n    {KEY}: "80"\n'
        assert not (root / "db-a.yaml").exists()

    def test_a_tenant_in_a_subdirectory_is_patched_there(self, tmp_path):
        root = _tree(tmp_path, {"team-x/db-x.yaml": f"tenants:\n  db-x:\n    {KEY}: 70\n"})
        doc = _json(root, "db-x", KEY, "75")
        assert doc["file"] == "team-x/db-x.yaml"
        assert f'{KEY}: "75"' in (root / "team-x" / "db-x.yaml").read_text()

    def test_only_the_named_tenant_of_a_shared_file_changes(self, tmp_path):
        root = _tree(tmp_path, {"team.yaml": (
            f"tenants:\n  db-a:\n    {KEY}: 70  # keep\n  db-b:\n    {KEY}: 60\n")})
        _json(root, "db-b", KEY, "65")
        assert (root / "team.yaml").read_text() == (
            f'tenants:\n  db-a:\n    {KEY}: 70 # keep\n  db-b:\n    {KEY}: "65"\n')

    def test_a_tenant_no_file_declares_gets_its_own_root_file(self, tmp_path):
        root = _tree(tmp_path, {})
        doc = _json(root, "db-new", KEY, "60")
        assert (doc["file"], doc["written"]) == ("db-new.yaml", True)
        assert (root / "db-new.yaml").read_text() == f'tenants:\n  db-new:\n    {KEY}: "60"\n'

    def test_a_written_threshold_passes_validate_config_quoting(self, tmp_path):
        """#5235：工具寫出的檔要過得了自己的檢查（json schema：閾值是字串）。"""
        import validate_config
        root = _tree(tmp_path, {"db-a.yaml": f'tenants:\n  db-a:\n    {KEY}: "80"\n'})
        _json(root, "db-a", KEY, "70")
        row = validate_config.check_yaml_quoting(str(root))
        assert row["status"] == validate_config.PASS, row

    def test_default_for_a_tenant_no_file_declares_writes_nothing(self, tmp_path):
        root = _tree(tmp_path, {})
        before = _snapshot(root)
        doc = _json(root, "db-new", KEY, "default")
        assert (doc["file"], doc["changed"], doc["status"]) == (None, False, "no-op")
        assert _snapshot(root) == before

    def test_two_files_declaring_the_tenant_are_refused_naming_both(self, tmp_path):
        root = _tree(tmp_path, {"a.yaml": "tenants:\n  db-a: {}\n",
                                "b.yaml": "tenants:\n  db-a: {}\n"})
        before = _snapshot(root)
        r = _run(root, "db-a", KEY, "80")
        assert r.returncode == 2 and r.stdout == ""
        # Refused by the tool's own lookup (`tenant_declared_twice`): both
        # files named, nothing written.
        assert "a.yaml" in r.stderr and "b.yaml" in r.stderr
        assert _snapshot(root) == before

    def test_an_unreadable_path_refuses_even_when_a_file_declares_the_tenant(
            self, tmp_path, monkeypatch):
        """The unreadable path may declare the tenant too, so the file found
        is not known to be the only one (the CLI's tree read refuses this
        first; the lookup does not lean on that)."""
        import types
        root = _tree(tmp_path, {"a.yaml": "tenants:\n  db-a: {}\n"})
        unknown = [types.SimpleNamespace(file="broken.yaml", kind="syntax_error")]
        monkeypatch.setattr(pc._lib_parse_cache, "declared_tenants",
                            lambda reader: ({"db-a": ["a.yaml"]}, unknown))
        with pytest.raises(pc.CallerError, match="broken.yaml") as exc:
            pc.tenant_file(str(root), "db-a")
        assert exc.value.reason == "tree_unreadable"

    @pytest.mark.parametrize("tenant", ["_hidden", ".dot", "a b", "CON", "-x", "a:b",
                                        "a\nb", "x\\y", "../evil", ""])
    def test_a_new_file_for_a_name_that_is_not_a_tenant_id_is_refused(self, tmp_path,
                                                                       tenant):
        """ADR-202: the route generator refuses any other id, and the name
        could carry a space, a newline or a path into the new file's name."""
        root = _tree(tmp_path, {})
        before = _snapshot(root)
        with pytest.raises(pc.PatchRefused, match="does not create") as exc:
            pc.new_file_name(tenant)
        assert exc.value.reason == "write_refused"
        r = _run(root, "--", tenant, KEY, "80")
        assert r.returncode == 2 and r.stdout == ""
        assert "Traceback" not in r.stderr
        assert _snapshot(root) == before


# ── 2. 三態 ──────────────────────────────────────────────────────────


class TestThreeStates:

    def test_default_removes_the_key_and_keeps_the_block(self, tmp_path):
        root = _tree(tmp_path, {"db-a.yaml": f"tenants:\n  db-a:\n    {KEY}: 70\n"})
        doc = _json(root, "db-a", KEY, "default")
        assert doc["after"] == {"value": None, "state": "key removed"}
        assert (root / "db-a.yaml").read_text() == "tenants:\n  db-a: {}\n"

    def test_disable_is_written_as_a_string(self, tmp_path):
        root = _tree(tmp_path, {"db-a.yaml": f"tenants:\n  db-a:\n    {KEY}: 70\n"})
        doc = _json(root, "db-a", KEY, "disable")
        assert doc["after"] == {"value": "disable", "state": "disabled"}
        assert f'{KEY}: "disable"' in (root / "db-a.yaml").read_text()

    def test_a_severity_value_is_written_as_a_string(self, tmp_path):
        root = _tree(tmp_path, {"db-a.yaml": f"tenants:\n  db-a:\n    {KEY}: 70\n"})
        _json(root, "db-a", KEY, "90:critical")
        assert f'{KEY}: "90:critical"' in (root / "db-a.yaml").read_text()

    def test_the_value_already_written_is_a_no_op(self, tmp_path):
        """`'70'` typed as `70`: the node is left as written (a string stays
        a string), so nothing changes."""
        root = _tree(tmp_path, {"db-a.yaml": f"tenants:\n  db-a:\n    {KEY}: '70'\n"})
        before = _snapshot(root)
        doc = _json(root, "db-a", KEY, "70")
        assert (doc["changed"], doc["status"], doc["written"]) == (False, "no-op", False)
        assert _snapshot(root) == before


# ── 3. --diff ────────────────────────────────────────────────────────


class TestDiff:

    @pytest.mark.parametrize("value, changed", [("80", True), ("70", False)])
    def test_diff_writes_nothing_and_says_what_apply_would(self, tmp_path, value, changed):
        root = _tree(tmp_path, {"db-a.yaml": f"tenants:\n  db-a:\n    {KEY}: 70\n"})
        before = _snapshot(root)
        doc = _json(root, "--diff", "db-a", KEY, value)
        assert (doc["status"], doc["changed"], doc["written"]) == ("dry_run", changed, False)
        assert doc["affected_alerts"] == ["MariaDBHighConnections", "MariaDBSystemBottleneck"]
        assert _snapshot(root) == before

    def test_diff_text(self, tmp_path):
        root = _tree(tmp_path, {"db-a.yaml": f"tenants:\n  db-a:\n    {KEY}: 70\n"})
        r = _run(root, "--diff", "db-a", KEY, "80")
        assert r.returncode == 0, r.stderr
        assert "+ After:  custom: 80" in r.stdout and "File:     db-a.yaml" in r.stdout
        assert pc.CURRENT_VALUE_NOTE in r.stdout and "To apply" in r.stdout


# ── 4. da-guard 判 ───────────────────────────────────────────────────


class TestDaGuardJudges:

    def test_a_change_da_guard_refuses_writes_nothing(self, tmp_path):
        """A retired key (#3778) would worsen the tree: refused, named."""
        root = _tree(tmp_path, {"db-a.yaml": f"tenants:\n  db-a:\n    {KEY}: 70\n"})
        before = _snapshot(root)
        r = _run(root, "--json", "db-a", "mysql_connections", "90")
        assert r.returncode == 2 and r.stdout == ""
        assert "retired" in r.stderr and "nothing was written" in r.stderr
        assert _snapshot(root) == before

    def test_a_tenant_block_that_is_not_a_mapping_is_refused(self, tmp_path):
        root = _tree(tmp_path, {"db-a.yaml": "tenants:\n  db-a: [1, 2]\n"})
        before = _snapshot(root)
        r = _run(root, "db-a", KEY, "80")
        assert r.returncode == 2 and _snapshot(root) == before


# ── 5. CLI ───────────────────────────────────────────────────────────


class TestCli:

    def test_no_kubectl_is_needed(self, tmp_path):
        """The cluster editor is gone: a kubectl first on PATH that records
        any call is never started, and the write still happens."""
        root = _tree(tmp_path, {"db-a.yaml": f"tenants:\n  db-a:\n    {KEY}: 70\n"})
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        marker = tmp_path / "kubectl-was-called"
        kubectl = bin_dir / "kubectl"
        kubectl.write_text(f"#!/bin/sh\ntouch '{marker}'\nexit 1\n", encoding="utf-8")
        kubectl.chmod(0o755)
        r = _run(root, "db-a", KEY, "80", path=f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
        assert r.returncode == 0, r.stderr
        assert not marker.exists()
        assert "Next: review it (git diff)" in r.stdout

    def test_the_json_document(self, tmp_path):
        root = _tree(tmp_path, {"db-a.yaml": f"tenants:\n  db-a:\n    {KEY}: 70\n"})
        doc = _json(root, "db-a", KEY, "80")
        assert set(doc) == {"tenant", "metric_key", "file", "after", "changed", "status",
                            "written", "affected_alerts"}

    def test_config_dir_is_required(self):
        r = subprocess.run([sys.executable, str(_TOOL), "db-a", KEY, "80"],
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
        assert r.returncode == 2 and "--config-dir" in r.stderr

    def test_a_config_dir_that_is_not_there_is_named(self, tmp_path):
        r = _run(tmp_path / "nope", "--json", "db-a", KEY, "80")
        assert r.returncode == 2 and r.stdout == "" and "--config-dir" in r.stderr

    def test_the_cluster_flags_are_gone(self, tmp_path):
        root = _tree(tmp_path, {})
        for flag in ("--namespace", "--configmap", "--reload-timeout"):
            r = _run(root, flag, "x", "db-a", KEY, "80")
            assert r.returncode == 2 and "unrecognized arguments" in r.stderr, flag

    def test_affected_alerts_unknown_is_none_not_empty(self, monkeypatch):
        """No rule pack read is "unknown", not "no alert reads it" ([])."""
        monkeypatch.setattr(pc, "alerts_for_key", lambda key: None)
        assert pc.find_affected_alerts(KEY) is None

    def test_a_reserved_key_is_not_looked_up(self, capsys, monkeypatch):
        """`_silent_mode` is read through its own metric, not a threshold key:
        the threshold lookup would say "none" although TenantSilent* reads it."""
        monkeypatch.setattr(pc, "alerts_for_key", lambda key: ())
        assert pc.find_affected_alerts("_silent_mode") is None
        assert pc._state("critical", "_silent_mode")["state"] == "set: critical"
        pc.print_result({"tenant": "db-a", "metric_key": "_silent_mode", "file": "db-a.yaml",
                         "after": {"value": "critical", "state": "set: critical"},
                         "changed": True, "status": "applied", "written": True,
                         "affected_alerts": None})
        out = capsys.readouterr().out
        assert "not looked up (a reserved key" in out and "none (" not in out

    @pytest.mark.parametrize("alerts, line", [
        (["MariaDBHighConnections"], "Affected alerts: MariaDBHighConnections"),
        ([], "Affected alerts: none (no rule-pack alert reads this key)"),
        (None, "Affected alerts: unknown (rule packs not read; stderr says why)"),
    ])
    def test_affected_alerts_line(self, capsys, alerts, line):
        pc.print_result({"tenant": "db-a", "metric_key": KEY, "file": "db-a.yaml",
                         "after": {"value": "50", "state": "custom: 50"}, "changed": True,
                         "status": "applied", "written": True, "affected_alerts": alerts})
        assert line in capsys.readouterr().out
