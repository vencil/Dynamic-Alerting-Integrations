"""Tests for offboard_tenant.py — Safe Tenant offboarding tool."""
from __future__ import annotations

import os
import sys

import pytest
from _platform_fs import symlink_or_skip  # noqa: E402
import yaml

_TOOLS_DIR = os.path.join(os.path.dirname(__file__), '..', '..', 'scripts', 'tools', 'ops')
sys.path.insert(0, _TOOLS_DIR)

import offboard_tenant as ot  # noqa: E402


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _make_config_dir(tmp_path, configs):
    """Create a conf.d directory with YAML config files.

    configs: dict of filename -> yaml_content_dict
    """
    d = tmp_path / "conf.d"
    d.mkdir()
    for name, data in configs.items():
        (d / name).write_text(yaml.dump(data), encoding="utf-8")
    return str(d)


# ---------------------------------------------------------------------------
# find_config_file
# ---------------------------------------------------------------------------
class TestFindConfigFile:
    def test_yaml_extension(self, tmp_path):
        d = tmp_path / "conf.d"
        d.mkdir()
        (d / "db-a.yaml").write_text("tenants:\n  db-a:\n    mysql_connections: '80'\n")
        assert ot.find_config_file("db-a", str(d)) == str(d / "db-a.yaml")

    def test_yml_extension(self, tmp_path):
        d = tmp_path / "conf.d"
        d.mkdir()
        (d / "db-a.yml").write_text("tenants:\n  db-a:\n    mysql_connections: '80'\n")
        assert ot.find_config_file("db-a", str(d)) == str(d / "db-a.yml")

    def test_not_found(self, tmp_path):
        d = tmp_path / "conf.d"
        d.mkdir()
        assert ot.find_config_file("db-x", str(d)) is None


# ---------------------------------------------------------------------------
# load_all_configs
# ---------------------------------------------------------------------------
class TestLoadAllConfigs:
    def test_loads_multiple_files(self, tmp_path):
        configs = {
            "db-a.yaml": {"tenants": {"db-a": {"mysql_connections": "80"}}},
            "db-b.yaml": {"tenants": {"db-b": {"pg_connections": "100"}}},
        }
        d = _make_config_dir(tmp_path, configs)
        result = ot.load_all_configs(d)
        assert len(result) == 2
        assert "db-a.yaml" in result
        assert "db-b.yaml" in result

    def test_skips_dotfiles(self, tmp_path):
        d = tmp_path / "conf.d"
        d.mkdir()
        (d / ".hidden.yaml").write_text("hidden: true\n")
        (d / "db-a.yaml").write_text("tenants:\n  db-a:\n    x: '1'\n")
        result = ot.load_all_configs(str(d))
        assert len(result) == 1
        assert ".hidden.yaml" not in result

    def test_empty_directory(self, tmp_path):
        d = tmp_path / "conf.d"
        d.mkdir()
        result = ot.load_all_configs(str(d))
        assert len(result) == 0

    def test_invalid_yaml_refuses_the_run(self, tmp_path, capsys):
        d = tmp_path / "conf.d"
        d.mkdir()
        (d / "bad.yaml").write_text("this: is: not: valid: yaml: {{{\n")
        (d / "good.yaml").write_text("tenants:\n  db-a:\n    x: '1'\n")
        err = _refused(capsys, ot.load_all_configs, str(d))
        assert "ERROR: bad.yaml:" in err and "good.yaml" not in err, err


# ---------------------------------------------------------------------------
# check_cross_references
# ---------------------------------------------------------------------------
class TestCheckCrossReferences:
    def test_no_references(self, tmp_path):
        configs = {
            "db-a.yaml": {"tenants": {"db-a": {"mysql_connections": "80"}}},
            "db-b.yaml": {"tenants": {"db-b": {"pg_connections": "100"}}},
        }
        d = _make_config_dir(tmp_path, configs)
        all_configs = ot.load_all_configs(d)
        refs = ot.check_cross_references("db-a", all_configs)
        assert refs == []

    def test_found_reference(self, tmp_path):
        configs = {
            "db-a.yaml": {"tenants": {"db-a": {"mysql_connections": "80"}}},
            "_defaults.yaml": {"inherit_from": "db-a"},
        }
        d = _make_config_dir(tmp_path, configs)
        all_configs = ot.load_all_configs(d)
        refs = ot.check_cross_references("db-a", all_configs)
        assert "_defaults.yaml" in refs

    def test_skips_own_file(self, tmp_path):
        configs = {
            "db-a.yaml": {"tenants": {"db-a": {"note": "db-a config"}}},
        }
        d = _make_config_dir(tmp_path, configs)
        all_configs = ot.load_all_configs(d)
        refs = ot.check_cross_references("db-a", all_configs)
        assert refs == []


    # 重構 W2：以前是子字串比對，`t-1` 會把只提到 `t-10` 的檔當成引用。
    @pytest.mark.parametrize("ref", ["t-10", "t-1-replica", "xt-1", "t-1x"])
    def test_another_tenant_containing_the_id_is_not_a_reference(self, tmp_path, ref):
        configs = {
            "t-1.yaml": {"tenants": {"t-1": {"mysql_connections": "80"}}},
            "shared.yaml": {"routing": {"members": [ref], "note": f"see {ref}"}},
        }
        d = _make_config_dir(tmp_path, configs)
        assert ot.check_cross_references("t-1", ot.load_all_configs(d)) == []

    @pytest.mark.parametrize("text", ["t-1", 'tenant="t-1"', "t-1.yaml", "route to t-1, t-2"])
    def test_the_id_as_a_whole_token_is_a_reference(self, tmp_path, text):
        configs = {
            "t-1.yaml": {"tenants": {"t-1": {"mysql_connections": "80"}}},
            "shared.yaml": {"note": text},
        }
        d = _make_config_dir(tmp_path, configs)
        assert ot.check_cross_references("t-1", ot.load_all_configs(d)) == ["shared.yaml"]


# ---------------------------------------------------------------------------
# get_tenant_metrics
# ---------------------------------------------------------------------------
class TestGetTenantMetrics:
    def test_returns_metrics(self, tmp_path):
        configs = {
            "db-a.yaml": {"tenants": {"db-a": {"mysql_connections": "80", "mysql_threads_running": "75"}}},
        }
        d = _make_config_dir(tmp_path, configs)
        all_configs = ot.load_all_configs(d)
        metrics = ot.get_tenant_metrics("db-a", all_configs)
        assert metrics == {"mysql_connections": "80", "mysql_threads_running": "75"}

    def test_returns_empty_for_missing_tenant(self, tmp_path):
        configs = {
            "db-a.yaml": {"tenants": {"db-a": {"mysql_connections": "80"}}},
        }
        d = _make_config_dir(tmp_path, configs)
        all_configs = ot.load_all_configs(d)
        metrics = ot.get_tenant_metrics("db-x", all_configs)
        assert metrics == {}

    def test_returns_empty_for_no_tenants_key(self, tmp_path):
        configs = {
            "_defaults.yaml": {"some_key": "value"},
        }
        d = _make_config_dir(tmp_path, configs)
        all_configs = ot.load_all_configs(d)
        metrics = ot.get_tenant_metrics("db-a", all_configs)
        assert metrics == {}


# ---------------------------------------------------------------------------
# run_precheck
# ---------------------------------------------------------------------------
class TestRunPrecheck:
    def test_pass_clean_tenant(self, tmp_path):
        configs = {
            "db-a.yaml": {"tenants": {"db-a": {"mysql_connections": "80"}}},
            "db-b.yaml": {"tenants": {"db-b": {"pg_connections": "100"}}},
        }
        d = _make_config_dir(tmp_path, configs)
        can_proceed, report = ot.run_precheck("db-a", d)
        assert can_proceed is True
        report_text = "\n".join(report)
        assert "Pre-check 通過" in report_text or "可安全下架" in report_text

    def test_fail_missing_file(self, tmp_path):
        d = _make_config_dir(tmp_path, {
            "db-b.yaml": {"tenants": {"db-b": {"pg_connections": "100"}}},
        })
        can_proceed, report = ot.run_precheck("db-a", d)
        report_text = "\n".join(report)
        assert "找不到設定檔案" in report_text

    def test_warn_cross_reference(self, tmp_path):
        configs = {
            "db-a.yaml": {"tenants": {"db-a": {"mysql_connections": "80"}}},
            "_defaults.yaml": {"ref": "db-a"},
        }
        d = _make_config_dir(tmp_path, configs)
        can_proceed, report = ot.run_precheck("db-a", d)
        assert can_proceed is True  # cross-ref is a warning, not a blocker
        report_text = "\n".join(report)
        assert "跨檔案引用" in report_text

    def test_lists_metrics(self, tmp_path):
        configs = {
            "db-a.yaml": {"tenants": {"db-a": {"mysql_connections": "80", "mysql_threads_running": "75"}}},
        }
        d = _make_config_dir(tmp_path, configs)
        _, report = ot.run_precheck("db-a", d)
        report_text = "\n".join(report)
        assert "mysql_connections" in report_text
        assert "2 個" in report_text


# ---------------------------------------------------------------------------
# execute_offboard
# ---------------------------------------------------------------------------
class TestExecuteOffboard:
    def test_deletes_file(self, tmp_path):
        configs = {
            "db-a.yaml": {"tenants": {"db-a": {"mysql_connections": "80"}}},
        }
        d = _make_config_dir(tmp_path, configs)
        result = ot.execute_offboard("db-a", d)
        assert result is True
        assert not os.path.exists(os.path.join(d, "db-a.yaml"))

    def test_missing_file(self, tmp_path):
        d = _make_config_dir(tmp_path, {})
        result = ot.execute_offboard("db-x", d)
        assert result is False

    def test_a_file_gone_before_the_write_is_not_a_deletion(self, tmp_path, monkeypatch, capsys):
        # #3206: the delete goes to da-guard write; a file no longer there
        # when it judges is `unchanged` — nothing deleted, and --execute does
        # not end as a success.
        d = _make_config_dir(tmp_path, {})
        monkeypatch.setattr(ot, "find_carriers", lambda tenant, config_dir: ["db-a.yaml"])
        assert ot.execute_offboard("db-a", d) is False
        assert "沒有刪除任何檔" in capsys.readouterr().err
        monkeypatch.setattr(ot, "run_precheck", lambda *a, **k: (True, []))
        monkeypatch.setattr(sys, "argv", ["offboard_tenant.py", "db-a", "--config-dir", d,
                                          "--execute", "--skip-state-check"])
        with pytest.raises(SystemExit) as exc_info:
            ot.main()
        assert exc_info.value.code == 2


# ---------------------------------------------------------------------------
# main CLI
# ---------------------------------------------------------------------------
class TestMainCLI:
    def test_precheck_mode(self, tmp_path, capsys):
        configs = {
            "db-a.yaml": {"tenants": {"db-a": {"mysql_connections": "80"}}},
        }
        d = _make_config_dir(tmp_path, configs)

        with pytest.raises(SystemExit) if False else __import__("contextlib").nullcontext():
            import sys as _sys
            _sys.argv = ["offboard_tenant.py", "db-a", "--config-dir", d]
            ot.main()

        captured = capsys.readouterr()
        assert "Pre-check" in captured.out

    def test_execute_mode(self, tmp_path, capsys):
        configs = {
            "db-a.yaml": {"tenants": {"db-a": {"mysql_connections": "80"}}},
        }
        d = _make_config_dir(tmp_path, configs)

        import sys as _sys
        # #2883: without --state, --execute needs an explicit --skip-state-check.
        _sys.argv = ["offboard_tenant.py", "db-a", "--config-dir", d, "--execute", "--skip-state-check"]
        ot.main()

        captured = capsys.readouterr()
        assert "已刪除" in captured.out
        assert not os.path.exists(os.path.join(d, "db-a.yaml"))

    def test_execute_fails_on_precheck_failure(self, tmp_path):
        """If config file doesn't exist, precheck fails and execute should not proceed."""
        d = _make_config_dir(tmp_path, {})

        import sys as _sys
        _sys.argv = ["offboard_tenant.py", "db-nonexistent", "--config-dir", d, "--execute",
                     "--skip-state-check"]
        with pytest.raises(SystemExit) as exc_info:
            ot.main()
        assert exc_info.value.code == 1


# ---------------------------------------------------------------------------
# #1607 — unusable-entry reporting, called IN-PROCESS
# ---------------------------------------------------------------------------
#
# ⛔ The cross-tool harness drives this tool through `subprocess`, which is
# right for asserting operator-visible output but leaves these branches
# unmeasured: `[tool.coverage.run]` sets no `concurrency` /
# `COVERAGE_PROCESS_START`, so a child process is not counted. Measured on the
# PR that added the harness: this file went -2.2%. These call the functions
# directly, so the branches are both asserted and measured.


def _confd_with_unusable(tmp_path):
    root = tmp_path / "conf.d"
    root.mkdir()
    (root / "_defaults.yaml").write_text(
        "defaults:\n  pg_connections: 80\n", encoding="utf-8")
    (root / "alpha.yaml").write_text(
        "tenants:\n  alpha:\n    pg_connections: 90\n", encoding="utf-8")
    (root / "notes.yaml").mkdir()
    symlink_or_skip(root / "gone.yaml", (root / "broken.yaml"))
    return root


def _refused(capsys, fn, *args):
    """*fn(*args)* ends the run through the shared refusal (#3206): exit 2;
    returns its stderr."""
    with pytest.raises(SystemExit) as ei:
        fn(*args)
    assert ei.value.code == 2
    return capsys.readouterr().err


def test_load_all_configs_refuses_a_tree_with_unusable_entries(tmp_path, capsys):
    """#3206: they were a ⚠️ line and skipped; a path da-guard validation
    names now refuses the run, every one named, before the pre-check."""
    root = _confd_with_unusable(tmp_path)
    err = _refused(capsys, ot.load_all_configs, str(root))
    assert "ERROR: notes.yaml:" in err and "ERROR: broken.yaml:" in err, err
    assert "(not_regular_file: a directory with a config file name" in err
    assert "(read_failure: the path cannot be statted" in err


def test_load_all_configs_is_quiet_on_a_clean_tree(tmp_path, capsys):
    """⛔ Blast radius: a healthy conf.d must gain no new output."""
    root = tmp_path / "conf.d"
    root.mkdir()
    (root / "alpha.yaml").write_text(
        "tenants:\n  alpha: {}\n", encoding="utf-8")

    ot.load_all_configs(str(root))

    assert capsys.readouterr().out == ""


def test_find_config_file_refuses_beside_a_directory_shaped_carrier(
        tmp_path, capsys):
    """`notes.yaml/` is not a config file — and a path da-guard validation
    names: the lookup refuses the run (#3206), naming it, instead of a miss
    an operator could read as "there is nothing here to remove"."""
    root = _confd_with_unusable(tmp_path)
    err = _refused(capsys, ot.find_config_file, "alpha", str(root))
    assert "ERROR: notes.yaml:" in err, err


def test_a_config_dir_that_is_a_file_is_refused_by_the_run_naming_the_flag(
        tmp_path, da_guard_env):
    """#3902: --config-dir is a declared input, judged once by the run — a
    path that is a FILE is rc 2, one line naming the flag, never "no such
    tenant" (rc 1). ⛔ `find_config_rel` / `find_carriers` take no look of
    their own at the path (their `is_dir()` read a tree gone after the
    judgement as a tenant with no file): handed such a path as a library,
    the reader's refusal is what comes out."""
    import subprocess
    not_a_dir = tmp_path / "conf.d"
    not_a_dir.write_text("i am a file\n", encoding="utf-8")

    proc = subprocess.run(
        [sys.executable, ot.__file__, "alpha", "--config-dir", str(not_a_dir)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
        timeout=120, stdin=subprocess.DEVNULL)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert f"ERROR: --config-dir {not_a_dir}: " in proc.stderr, proc.stderr
    assert "Traceback" not in proc.stderr and "Pre-check" not in proc.stdout

    for fn in (ot.find_config_file, ot.find_carriers):
        with pytest.raises(ot._lib_parse_tree.ParseTreeError):
            fn("alpha", str(not_a_dir))


def test_precheck_explains_a_tenant_whose_carrier_is_unusable(
        tmp_path, capsys):
    """A pre-check that answered "找不到設定檔案" for `notes.yaml/` let an
    operator read it as "there is nothing here to remove"; the run is
    refused instead, saying why (#3206)."""
    root = _confd_with_unusable(tmp_path)
    err = _refused(capsys, ot.run_precheck, "notes", str(root))
    assert "ERROR: notes.yaml:" in err and "(not_regular_file: a directory" in err, err


# ---------------------------------------------------------------------------
# #2179 — a file the pre-check cannot read is a failed pre-check, not a pass
# ---------------------------------------------------------------------------
#
# #2179 step 0: `_platform.yaml` with a key written twice under
# `tenants.<tenant>` could not be read, so the cross-reference it holds was
# invisible and the pre-check printed "✅ 無跨檔案引用" + "✅ Pre-check 通過",
# rc 0 — and `--execute` deleted the tenant file.


def _confd_with_unreadable_platform(tmp_path):
    root = tmp_path / "conf.d"
    root.mkdir()
    (root / "_defaults.yaml").write_text("defaults:\n  cpu: 70\n", encoding="utf-8")
    (root / "_platform.yaml").write_text(
        'tenants:\n  tenant-a:\n    mem: "44"\n    mem: "45"\n', encoding="utf-8")
    (root / "tenant-a.yaml").write_text(
        'tenants:\n  tenant-a:\n    cpu: "80"\n', encoding="utf-8")
    return root


def test_precheck_names_an_unreadable_file_and_never_passes(tmp_path, capsys):
    root = _confd_with_unreadable_platform(tmp_path)
    err = _refused(capsys, ot.run_precheck, "tenant-a", str(root))
    assert "ERROR: _platform.yaml:" in err, err
    assert "Pre-check 通過" not in err


def test_precheck_mode_exits_nonzero_when_the_precheck_fails(tmp_path, monkeypatch):
    root = _confd_with_unreadable_platform(tmp_path)
    monkeypatch.setattr(sys, "argv", ["offboard_tenant.py", "tenant-a", "--config-dir", str(root)])

    with pytest.raises(SystemExit) as exc_info:
        ot.main()
    assert exc_info.value.code == 2  # #3206: the shared refusal, before the pre-check


def test_precheck_mode_exits_nonzero_for_a_missing_tenant(tmp_path, monkeypatch):
    d = _make_config_dir(tmp_path, {})
    monkeypatch.setattr(sys, "argv", ["offboard_tenant.py", "tenant-x", "--config-dir", d])

    with pytest.raises(SystemExit) as exc_info:
        ot.main()
    assert exc_info.value.code == 1


def test_execute_refuses_when_a_file_is_unreadable(tmp_path, monkeypatch):
    root = _confd_with_unreadable_platform(tmp_path)
    monkeypatch.setattr(sys, "argv",
                        ["offboard_tenant.py", "tenant-a", "--config-dir", str(root), "--execute"])

    with pytest.raises(SystemExit) as exc_info:
        ot.main()
    assert exc_info.value.code == 2  # #3206: refused before anything is deleted
    assert (root / "tenant-a.yaml").exists(), "the tenant file must not be deleted"


def test_precheck_mode_with_only_a_warning_still_exits_zero(tmp_path, monkeypatch):
    """Paired control: a cross-reference is a ⚠️, not a ❌ — rc stays 0."""
    d = _make_config_dir(tmp_path, {
        "tenant-a.yaml": {"tenants": {"tenant-a": {"cpu": "80"}}},
        "_platform.yaml": {"tenants": {"tenant-a": {"mem": "44"}}},
    })
    monkeypatch.setattr(sys, "argv", ["offboard_tenant.py", "tenant-a", "--config-dir", d])

    ot.main()  # no SystemExit
