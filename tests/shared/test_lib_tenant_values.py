"""_lib_tenant_values：經 da-guard served-values 讀出 /metrics 實際發出的租戶值（#2115）。

測試用真的 da-guard：conftest 的 session 級 fixture `da_guard_binary` 以 `go build` 建到 tmp 目錄。建不起來
（含沒有 go）一律 fail、不 skip——這支 lib 的全部意義就是「值來自 Go」，
量不到 Go 的測試綠燈等於沒測。
"""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
from pathlib import Path

import pytest

#: Library mechanics on trees Go names paths on, as the judges use them
#: (`judging_run`, #3206); a tool run refuses such a tree instead.
pytestmark = pytest.mark.usefixtures("judging_run")
from _platform_fs import require_file_name, require_shebang_scripts, symlink_or_skip  # noqa: E402

import _lib_tenant_values as tv
from _lib_io import YamlFileError

@pytest.fixture(scope="session")
def da_guard(da_guard_binary) -> str:
    """conftest 的 `da_guard_binary`：同一次 session build（沒有 go 或建不起來就 fail）。"""
    return da_guard_binary


def _tree(root: Path, files: dict[str, str]) -> Path:
    conf_d = root / "conf.d"
    for rel, body in files.items():
        p = conf_d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    return conf_d


_DEFAULTS = "defaults:\n  mysql_connection_usage_percent: 80\n"
_CONTROL = "tenants:\n  tenant-b:\n    _silent_mode: disable\n"
# 維度鍵要它的 label 在 `dimensions:` 宣告過才送出（#3475）；下面兩支要的是
# exporter 建 series 時才丟的列，所以先宣告。
_DEFAULTS_DROP_DIMS = "dimensions:\n  mysql_connection_usage_percent: [__name__, __x, q]\n" + _DEFAULTS

# 同一個值（55）分別只寫在三個地方；tenant-b 是對照組，永遠吃 defaults 的 80。
_WHERE = {
    "defaults": {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 55\n",
        "tenant-a.yaml": "tenants:\n  tenant-a:\n    _silent_mode: disable\n",
        "tenant-b.yaml": "tenants:\n  tenant-b:\n    mysql_connection_usage_percent: 80\n",
    },
    "platform-tenants": {
        "_defaults.yaml": _DEFAULTS + "tenants:\n  tenant-a:\n    mysql_connection_usage_percent: 55\n",
        "tenant-a.yaml": "tenants:\n  tenant-a:\n    _silent_mode: disable\n",
        "tenant-b.yaml": _CONTROL,
    },
    "tenant-file": {
        "_defaults.yaml": _DEFAULTS,
        "tenant-a.yaml": "tenants:\n  tenant-a:\n    mysql_connection_usage_percent: 55\n",
        "tenant-b.yaml": _CONTROL,
    },
}


@pytest.mark.parametrize("where", sorted(_WHERE))
def test_value_is_read_wherever_it_is_written(where, tmp_path, da_guard):
    conf_d = _tree(tmp_path, _WHERE[where])
    got = tv.load_served_values(conf_d, binary=da_guard)
    assert got["tenant-a"].values["mysql_connection_usage_percent"] == 55
    assert got["tenant-a"].severities["mysql_connection_usage_percent"] == "warning"
    assert got["tenant-b"].values["mysql_connection_usage_percent"] == 80  # 對照組不變


def test_at_is_passed_through(tmp_path, da_guard):
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": _DEFAULTS,
        "tenant-a.yaml": "tenants:\n  tenant-a:\n    mysql_connection_usage_percent:\n      default: \"70\"\n"
                         "      overrides:\n        - window: \"01:00-09:00\"\n          value: \"95\"\n",
    })
    inside = tv.load_served_values(conf_d, at="2026-07-01T03:00:00Z", binary=da_guard)
    outside = tv.load_served_values(conf_d, at="2026-07-01T12:00:00Z", binary=da_guard)
    assert inside["tenant-a"].values["mysql_connection_usage_percent"] == 95
    assert outside["tenant-a"].values["mysql_connection_usage_percent"] == 70


def test_disabled_value_is_unserved(tmp_path, da_guard):
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": _DEFAULTS,
        "tenant-a.yaml": "tenants:\n  tenant-a:\n    mysql_connection_usage_percent: disable\n",
    })
    got = tv.load_served_values(conf_d, binary=da_guard)["tenant-a"]
    assert "mysql_connection_usage_percent" not in got.values
    assert got.unserved == {"mysql_connection_usage_percent": "disable"}
    assert got.tenant_id == "tenant-a"


def test_parse_failed_raises_yaml_file_error_naming_the_file(tmp_path, da_guard):
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": _DEFAULTS,
        "tenant-a.yaml": "tenants:\n  tenant-a:\n    mysql_connection_usage_percent: 70\n",
        "tenant-b.yaml": "tenants:\n  tenant-b: [1]\n",
    })
    with pytest.raises(YamlFileError) as ei:
        tv.load_served_values(conf_d, binary=da_guard)
    assert isinstance(ei.value, tv.ParseFailedError)
    assert ei.value.path == str(conf_d / "tenant-b.yaml")
    assert "tenant-b.yaml" in str(ei.value)
    assert "\n" not in str(ei.value)  # YamlFileError 的單行契約不變
    # da-guard 的 stderr 整份附在 stderr_lines（exporter 的解析原因在其中），不篩選。
    assert any("cannot unmarshal" in ln for ln in ei.value.stderr_lines), ei.value.stderr_lines
    assert any("cannot be decoded" in ln for ln in ei.value.stderr_lines), ei.value.stderr_lines


def test_nonzero_exit_raises_with_stderr(tmp_path, da_guard):
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": _DEFAULTS,
        "a.yaml": "tenants:\n  tenant-a:\n    mysql_connection_usage_percent: 70\n",
        "b.yaml": "tenants:\n  tenant-a:\n    mysql_connection_usage_percent: 71\n",
    })
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_values(conf_d, binary=da_guard)
    assert ei.value.returncode == 2
    assert "duplicate tenant" in ei.value.stderr
    assert "duplicate tenant" in str(ei.value)


def test_missing_binary_raises_with_install_hint(tmp_path, monkeypatch):
    monkeypatch.setenv("DA_LANG", "en")
    monkeypatch.delenv("DA_GUARD_BINARY", raising=False)
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    with pytest.raises(tv.DaGuardNotFoundError) as ei:
        tv.load_served_values(tmp_path)
    msg = str(ei.value)
    assert "da-guard binary not found" in msg
    assert "DA_GUARD_BINARY" in msg and "scripts/ops/go_build.sh" in msg

    with pytest.raises(tv.DaGuardNotFoundError) as ei:
        tv.load_served_values(tmp_path, binary=str(tmp_path / "nope"))
    assert str(tmp_path / "nope") in str(ei.value)


def test_binary_resolution_order_env_then_path(tmp_path, monkeypatch, da_guard):
    conf_d = _tree(tmp_path, {"_defaults.yaml": _DEFAULTS,
                              "tenant-a.yaml": "tenants:\n  tenant-a:\n    mysql_connection_usage_percent: 70\n"})
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    monkeypatch.setenv("DA_GUARD_BINARY", da_guard)
    assert tv.load_served_values(conf_d)["tenant-a"].values["mysql_connection_usage_percent"] == 70
    monkeypatch.delenv("DA_GUARD_BINARY")
    monkeypatch.setattr(shutil, "which", lambda name: da_guard if name == "da-guard" else None)
    assert tv.load_served_values(conf_d)["tenant-a"].values["mysql_connection_usage_percent"] == 70


def test_every_exception_class_is_exported():
    """呼叫端要接的例外都得能從 __all__ 取到；新增例外卻漏加時轉紅。"""
    exceptions = {name for name, obj in vars(tv).items()
                  if isinstance(obj, type) and issubclass(obj, BaseException)
                  and not name.startswith("_")}
    assert exceptions, "no exception class found — the scan itself is broken"
    assert exceptions <= set(tv.__all__), sorted(exceptions - set(tv.__all__))
    assert {"YamlFileError", "DaGuardNotFoundError", "ServedValuesError"} <= exceptions


def test_env_var_name_is_the_dispatchers():
    """lib 與 `da-tools guard` 共用同一條解析路徑（同一個 dispatcher）。"""
    import guard_dispatch
    assert guard_dispatch.DISPATCHER.env_var == "DA_GUARD_BINARY"
    assert os.path.basename(guard_dispatch.DISPATCHER.binary_name) == "da-guard"


def test_threshold_values_are_floats(tmp_path, da_guard):
    """契約是 float：JSON 的整數（`70`）也要轉成 float，不能以 int 交出去。"""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": _DEFAULTS,
        "tenant-a.yaml": "tenants:\n  tenant-a:\n    mysql_connection_usage_percent: 70\n    _custom_alerts:\n"
                         "      - {recipe: threshold, name: q, metric: qd, op: \">\", window: 5m, threshold: \"100:warning\"}\n",
    })
    got = tv.load_served_values(conf_d, binary=da_guard)["tenant-a"]
    v = got.values["mysql_connection_usage_percent"]
    assert type(v) is float and v == 70.0
    row = got.values["_custom_alerts"][0]
    assert type(row["value"]) is float and row["value"] == 100.0


def test_non_finite_thresholds_become_floats(tmp_path, da_guard):
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": _DEFAULTS + "  redis_memory: 70\n  container_cpu: 75\n",
        "tenant-a.yaml": "tenants:\n  tenant-a:\n    mysql_connection_usage_percent: NaN\n    redis_memory: \"+Inf\"\n"
                         "    container_cpu: \"-inf:critical\"\n",
    })
    # #3140: a non-finite value is one the exporter refuses — it serves the
    # platform default (used to pin NaN / ±Inf served as written).
    got = tv.load_served_values(conf_d, binary=da_guard)["tenant-a"].values
    assert [(type(got[k]), got[k]) for k in ("mysql_connection_usage_percent", "redis_memory", "container_cpu")] == [
        (float, 80.0), (float, 70.0), (float, 75.0)]


@pytest.mark.parametrize("raw", ["NaN", "+Inf", "-Inf", "Infinity", float("nan"), float("inf"),
                                 float("-inf"), 10 ** 400, True, None, "80"])
def test_a_threshold_that_is_not_a_finite_number_is_refused(raw):
    """#4765: da-guard writes every served threshold as a finite JSON number;
    the text spellings it used to write for NaN / ±Inf, and the bare tokens
    Python's json module reads into a float, are a document this reader
    refuses (rc 2 to the caller), never a value to compare."""
    with pytest.raises(tv._ShapeError):
        tv._threshold(raw)


@pytest.mark.parametrize("raw, want", [(70, 70.0), (0.5, 0.5), (-3, -3.0)])
def test_a_finite_threshold_reads_as_a_float(raw, want):
    got = tv._threshold(raw)
    assert type(got) is float and got == want


def test_subprocess_gets_a_timeout(tmp_path, monkeypatch, da_guard):
    """repo 規則：subprocess 一律帶 timeout；呼叫端給的值要原樣傳下去。"""
    seen = {}
    real_run = subprocess.run

    def spy(*args, **kwargs):
        seen.update(kwargs)
        return real_run(*args, **kwargs)

    monkeypatch.setattr(tv.subprocess, "run", spy)
    conf_d = _tree(tmp_path, {"_defaults.yaml": _DEFAULTS,
                              "tenant-a.yaml": "tenants:\n  tenant-a:\n    mysql_connection_usage_percent: 70\n"})
    tv.load_served_values(conf_d, binary=da_guard)
    assert seen.get("timeout") == tv.DEFAULT_TIMEOUT
    tv.load_served_values(conf_d, binary=da_guard, timeout=7)
    assert seen.get("timeout") == 7


def test_dropped_rows_are_reported_apart(tmp_path, da_guard):
    """exporter 建不出 series 的列（例如 `__` 開頭的 label）不在 values，列在 dropped。"""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": _DEFAULTS_DROP_DIMS,
        "tenant-a.yaml": "tenants:\n  tenant-a:\n    mysql_connection_usage_percent{__x=\"x\"}: 5\n",
    })
    got = tv.load_served_values(conf_d, binary=da_guard)["tenant-a"]
    key = 'mysql_connection_usage_percent{__x="x"}'
    assert key not in got.values
    assert got.unserved[key] == "5"
    assert got.dropped[key] and "not a valid label name" in got.dropped[key][0]
    assert got.values["mysql_connection_usage_percent"] == 80.0


def test_dropped_rows_do_not_log_warn_on_stderr(tmp_path, da_guard):
    """被丟的列只進 JSON 的 dropped，不該在 da-guard 的 stderr 印出 WARN。"""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": _DEFAULTS_DROP_DIMS,
        "tenant-a.yaml": "tenants:\n  tenant-a:\n    mysql_connection_usage_percent{__name__=\"x\"}: 5\n"
                         "    mysql_connection_usage_percent{__x=\"y\"}: 4\n    mysql_connection_usage_percent{q=\"ok\"}: 6\n",
    })
    proc = subprocess.run([da_guard, "served-values", "--config-dir", str(conf_d)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=120)
    assert proc.returncode == 0, proc.stderr
    assert "WARN" not in proc.stderr, proc.stderr
    got = tv.load_served_values(conf_d, binary=da_guard)["tenant-a"]
    assert set(got.dropped) == {'mysql_connection_usage_percent{__name__="x"}', 'mysql_connection_usage_percent{__x="y"}'}


def test_non_utf8_file_name_raises_served_values_error(tmp_path, da_guard):
    """檔名不是 UTF-8：da-guard 整棵樹拒收（#3206，不論內容），lib raise 已列出的例外並以跳脫後的檔名點名。"""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": _DEFAULTS,
        "tenant-a.yaml": "tenants:\n  tenant-a:\n    mysql_connection_usage_percent: 70\n",
    })
    require_file_name(b"b\xff.yaml")
    (conf_d / os.fsdecode(b"b\xff.yaml")).write_bytes(b"tenants: [\n")
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_values(conf_d, binary=da_guard)
    assert ei.value.returncode == 2
    assert '"b\\xff.yaml" is not valid UTF-8' in str(ei.value)


# ── skipped：exporter 讀了、但不當租戶的檔（#2115 R3）────────────────────────

def test_skipped_names_files_that_declare_no_tenant(tmp_path, da_guard):
    """平面格式檔（無 `tenants:`）由 Go 判定、列進 skipped；lib 原樣交出檔名與原因。"""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": _DEFAULTS,
        "tenant-a.yaml": "tenants:\n  tenant-a:\n    mysql_connection_usage_percent: 70\n",
        "flat-t.yaml": "mysql_connection_usage_percent: 5\n",
        "team/flat-u.yml": "mysql_connection_usage_percent: 6\n",
    })
    tree = tv.load_served_tree(conf_d, binary=da_guard)
    assert [s.file for s in tree.skipped] == ["flat-t.yaml", "team/flat-u.yml"]
    assert all(s.reason.startswith("declares no tenant") for s in tree.skipped)
    assert set(tree.tenants) == {"tenant-a"}  # 平面檔不是租戶


def test_skipped_is_empty_on_a_clean_tree(tmp_path, da_guard):
    conf_d = _tree(tmp_path, {"_defaults.yaml": _DEFAULTS,
                              "tenant-a.yaml": "tenants:\n  tenant-a:\n    mysql_connection_usage_percent: 70\n"})
    assert tv.load_served_tree(conf_d, binary=da_guard).skipped == []


def test_print_load_warnings_prints_one_named_line_per_file(tmp_path, da_guard, capsys):
    require_file_name("flat[31m.yaml")
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": _DEFAULTS,
        "tenant-a.yaml": "tenants:\n  tenant-a:\n    mysql_connection_usage_percent: 70\n",
        "flat\x1b[31m.yaml": "mysql_connection_usage_percent: 5\n",
    })
    tv.print_load_warnings(tv.load_served_tree(conf_d, binary=da_guard))
    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 1, lines
    assert lines[0].startswith("WARN: flat") and ": declares no tenant" in lines[0]
    assert "\x1b" not in lines[0]  # 檔名來自樹，印到終端前已跳脫


def test_output_without_skipped_is_refused(tmp_path):
    """這支工具讀的 schema 卻沒有 skipped：不靜默當成「沒有略過的檔」，而是壞掉的輸出
    （#3703：較舊的形狀由 schema 指出，不由缺哪個欄位推斷）。"""
    fake = _old_da_guard(tmp_path, '{"schema": "%s", "config_hash": null, "at": "x", "parse_failed": [], "tenants": {}}'
                         % tv.SERVED_VALUES_SCHEMA)
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_tree(tmp_path, binary=fake)
    assert "skipped" in str(ei.value)
    assert ei.value.broken and not ei.value.stale, ei.value


def test_output_without_unreadable_is_refused(tmp_path):
    """這支工具讀的 schema 卻沒有 unreadable：不當成「每個檔都讀得到」，而是壞掉的輸出。"""
    fake = _old_da_guard(tmp_path, '{"schema": "%s", "config_hash": null, "at": "x", "parse_failed": [], "skipped": [], '
                         '"tenants": {}}' % tv.SERVED_VALUES_SCHEMA)
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_tree(tmp_path, binary=fake)
    assert "unreadable" in str(ei.value)
    assert ei.value.broken and not ei.value.stale, ei.value


def test_unreadable_raises_parse_failed_error_naming_file_and_reason(tmp_path, da_guard):
    """exporter 讀不到的檔（懸空 symlink）：raise ParseFailedError，path 指向該檔，
    訊息帶封閉值原因，`unreadable` 原樣交出。"""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": _DEFAULTS,
        "tenant-a.yaml": "tenants:\n  tenant-a:\n    mysql_connection_usage_percent: 70\n",
    })
    symlink_or_skip("missing.yaml", conf_d / "tenant-b.yaml")
    with pytest.raises(tv.ParseFailedError) as ei:
        tv.load_served_tree(conf_d, binary=da_guard)
    assert ei.value.path == str(conf_d / "tenant-b.yaml")
    assert ei.value.unreadable == [tv.UnreadableFile("tenant-b.yaml", "stat_error")]
    assert "cannot read 1 path(s): tenant-b.yaml (stat_error)" in str(ei.value)


def test_exit_on_served_values_error_is_rc2_one_line(capsys):
    @tv.exit_on_served_values_error
    def main():
        raise tv.ServedValuesError("da-guard served-values exited 2", 2, "duplicate tenant x\n")

    with pytest.raises(SystemExit) as ei:
        main()
    assert ei.value.code == 2
    err = capsys.readouterr().err
    assert err.startswith("ERROR: da-guard served-values exited 2") and "duplicate tenant" in err


def test_da_guard_warn_lines_are_kept_on_a_successful_run(tmp_path, da_guard, capsys):
    """rc 0 時 da-guard 的 WARN（例如指向目錄的 symlink 讀不到）不被丟掉：
    收進 `warnings`，`print_load_warnings` 逐行跳脫後轉印。"""
    conf_d = _tree(tmp_path, {"_defaults.yaml": _DEFAULTS,
                              "tenant-a.yaml": "tenants:\n  tenant-a:\n    mysql_connection_usage_percent: 70\n"})
    (conf_d / "realdir").mkdir()
    symlink_or_skip("realdir", conf_d / "tb.yaml")
    tree = tv.load_served_tree(conf_d, binary=da_guard)
    assert len(tree.stderr_lines) == 1, tree.stderr_lines
    assert tree.stderr_lines[0].startswith("WARN: cannot read ") and "tb.yaml" in tree.stderr_lines[0]
    tv.print_load_warnings(tree)
    assert capsys.readouterr().err.splitlines() == [tv.DA_GUARD_PREFIX + ln for ln in tree.stderr_lines]


def test_missing_binary_message_names_only_what_these_tools_take(monkeypatch, capsys):
    """decorator 不轉印 dispatcher 的訊息（那段講 `da-tools guard` 的 --da-guard-binary 旗標）。"""
    monkeypatch.delenv("DA_GUARD_BINARY", raising=False)
    @tv.exit_on_served_values_error
    def main():
        raise tv.DaGuardNotFoundError("Error: da-guard binary not found.\nResolution order:\n  1. --da-guard-binary <path>")

    with pytest.raises(SystemExit) as ei:
        main()
    assert ei.value.code == 2
    err = capsys.readouterr().err
    assert err.splitlines() == [f"ERROR: {tv.MISSING_BINARY_MESSAGE}"]
    assert "--da-guard-binary" not in err and "v2.8.0" not in err
    assert "$DA_GUARD_BINARY" in err and "$PATH" in err and "/usr/local/bin/da-guard" in err


def test_da_guard_binary_env_naming_no_file_is_said_so(monkeypatch, tmp_path, capsys):
    """F5：`$DA_GUARD_BINARY` 有設但那個路徑沒有檔案時，訊息印出該值並說是它不存在。"""
    missing = tmp_path / "no-such-da-guard"
    monkeypatch.setenv("DA_GUARD_BINARY", str(missing))

    @tv.exit_on_served_values_error
    def main():
        tv.load_served_tree(tmp_path)

    with pytest.raises(SystemExit) as ei:
        main()
    assert ei.value.code == 2
    err = capsys.readouterr().err
    assert err.splitlines() == [err.rstrip("\n")], err  # 一行
    assert f"$DA_GUARD_BINARY is set to '{missing}'" in err
    assert "no file exists at that path" in err


def test_served_values_error_stderr_is_printed_line_by_line(capsys):
    @tv.exit_on_served_values_error
    def main():
        raise tv.ServedValuesError("da-guard served-values exited 2", 2, "first\nsecond \x1b[31m\n")

    with pytest.raises(SystemExit):
        main()
    assert capsys.readouterr().err.splitlines() == [
        "ERROR: da-guard served-values exited 2",
        tv.DA_GUARD_PREFIX + "first", tv.DA_GUARD_PREFIX + "second ?[31m"]


# --- schedules / aliases（#2115 (c)）：只解析 da-guard 給的，不解讀排程 ---

_SCHEDULED = {
    "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n  mysql_threads_running: 30\n  redis_memory: 90\n",
    "tenant-a.yaml": (
        "tenants:\n  tenant-a:\n"
        "    mysql_connection_usage_percent:\n      default: \"70\"\n      overrides:\n"
        "        - window: \"22:00-06:00\"\n          value: \"95\"\n"
        "        - window: \"12:00-13:00\"\n          value: \"disable\"\n"
        "        - window: \"15:00-16:00\"\n          value: \"90:critical\"\n"
        "    mysql_cpu: 44\n"
        "    redis_memory:\n      default: \"95\"\n      expires: \"2026-01-01T00:00:00Z\"\n"
    ),
}


def test_schedules_are_parsed_as_da_guard_writes_them(tmp_path, da_guard):
    conf_d = _tree(tmp_path, _SCHEDULED)
    got = tv.load_served_values(conf_d, at="2026-07-01T03:00:00Z", binary=da_guard, schedules=True)["tenant-a"]
    S = tv.ScheduleSegment

    def ident(severity: str, component: str = "mysql", metric: str = "connection_usage_percent") -> tuple:
        return (tv.Series("user_threshold", {"tenant": "tenant-a", "component": component,
                                             "metric": metric, "severity": severity},
                          f"{component}_{metric}", False, {}, {}),)
    warn, crit = ident("warning"), ident("critical")
    assert got.schedules["mysql_connection_usage_percent"] == tv.KeySchedule([
        S("00:00", "06:00", 95.0, "warning", None, warn), S("06:00", "12:00", 70.0, "warning", None, warn),
        S("12:00", "13:00", None, None, reason="disabled"), S("13:00", "15:00", 70.0, "warning", None, warn),
        S("15:00", "16:00", 90.0, "critical", None, crit), S("16:00", "22:00", 70.0, "warning", None, warn),
        S("22:00", "24:00", 95.0, "warning", None, warn),
    ], None, None)
    segs = got.schedules["mysql_connection_usage_percent"].segments
    assert all(isinstance(s.value, float) for s in segs if s.value is not None)
    # #2750: series 照 da-guard 給的讀；與 --at 那一刻的 series 同一份 Go 讀數。
    assert got.series["mysql_connection_usage_percent"] == warn
    # 過期：整天是平台預設；expires 照寫、expired 是 Go 在 --at 的判定。
    assert got.schedules["redis_memory"] == tv.KeySchedule(
        [S("00:00", "24:00", 90.0, "warning", None, ident("warning", "redis", "memory"))],
        "2026-01-01T00:00:00Z", True)
    # --at 那一刻的 values 與 schedules 對應段一致（同一份 Go 讀數）。
    assert got.values["mysql_connection_usage_percent"] == 95


def test_ungatherable_segment_is_parsed_with_its_error(tmp_path, da_guard):
    """--at 以外的時段 /metrics Gather 不起來：da-guard 不 exit 2，該段帶 error；這裡只照搬。"""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n",
        "tenant-a.yaml": (
            "tenants:\n  tenant-a:\n    mysql_connection_usage_percent_critical: 95\n"
            "    mysql_connection_usage_percent:\n      default: \"70\"\n      overrides:\n"
            "        - window: \"15:00-16:00\"\n          value: \"90:critical\"\n"),
    })
    got = tv.load_served_values(conf_d, at="2026-07-01T03:00:00Z", binary=da_guard, schedules=True)["tenant-a"]
    segs = got.schedules["mysql_connection_usage_percent"].segments
    assert [s[:4] for s in segs] == [("00:00", "15:00", 70.0, "warning"), ("15:00", "16:00", None, None),
                                     ("16:00", "24:00", 70.0, "warning")]
    assert segs[0].error is None and segs[2].error is None
    assert segs[1].error and "HTTP 500" in segs[1].error


# #3877：01:00-03:00 的 `50:critical` 與 `_critical` 鍵是同一條 series，那段 /metrics
# Gather 不起來，其餘時段可以。
_WINDOW_COLLISION = {
    "_defaults.yaml": "defaults:\n  mysql_connections: 80\n",
    "tx.yaml": ("tenants:\n  tx:\n    mysql_connections_critical: \"95\"\n"
                "    mysql_connections:\n      default: \"70\"\n      overrides:\n"
                "        - window: \"01:00-03:00\"\n          value: \"50:critical\"\n"),
}


def test_served_schedules_do_not_depend_on_the_time_of_day(tmp_path, da_guard):
    """#3877：`load_served_schedules`（`--schedules-only`）在 Gather 不起來的時段之內與之外
    答案相同，那段是帶 error 的 segment；`--schedules` 在那段之內仍 exit 2（讀 --at 的值）。"""
    conf_d = _tree(tmp_path, _WINDOW_COLLISION)
    inside = tv.load_served_schedules(conf_d, at="2026-11-14T01:30:00Z", binary=da_guard)
    outside = tv.load_served_schedules(conf_d, at="2026-11-14T05:00:00Z", binary=da_guard)
    assert inside.tenants == outside.tenants
    segs = inside.tenants["tx"]["mysql_connections"].segments
    assert [s[:4] for s in segs] == [("00:00", "01:00", 70.0, "warning"), ("01:00", "03:00", None, None),
                                     ("03:00", "24:00", 70.0, "warning")]
    assert segs[1].error and "HTTP 500" in segs[1].error
    # #3991: the document names that part once for the tree, with the same text.
    assert inside.ungathered == outside.ungathered == (tv.UngatheredPart("01:00", "03:00", segs[1].error),)
    # 同一份 Go 讀數：與 --schedules 在 Gather 得起來的時刻給的 schedules 相同。
    full = tv.load_served_tree(conf_d, at="2026-11-14T05:00:00Z", binary=da_guard, schedules=True)
    assert {t: v.schedules for t, v in full.tenants.items()} == outside.tenants
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_tree(conf_d, at="2026-11-14T01:30:00Z", binary=da_guard, schedules=True)
    assert ei.value.returncode == 2 and not ei.value.binary_fault


def test_served_schedules_name_a_day_no_key_is_served_in(tmp_path, da_guard):
    """#3991：整天都 Gather 不起來時沒有任何鍵被送出，也就沒有 segment 能帶 error，
    租戶的 schedules 是空的；文件層的 `ungathered` 仍寫出整天（00:00–24:00）與原因。"""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n",
        "ta.yaml": ("tenants:\n  ta:\n    mysql_connection_usage_percent: \"70:critical\"\n"
                    "    mysql_connection_usage_percent_critical: \"95\"\n"),
    })
    day = tv.load_served_schedules(conf_d, at="2026-07-01T12:00:00Z", binary=da_guard)
    assert day.tenants == {"ta": {}}
    [part] = day.ungathered
    assert (part.start, part.end) == ("00:00", "24:00") and "HTTP 500" in part.error, day.ungathered


@pytest.mark.parametrize("ungathered", [
    "missing", "null", "{}", '[{"from": "00:00", "to": "24:00"}]', '["00:00-24:00"]',
], ids=["missing", "null", "object", "no-error", "string"])
def test_ungathered_not_of_its_shape_is_broken_output_and_recorded(tmp_path, ungathered):
    """#3991：帶這支工具讀的 schema 卻沒有（或寫壞）`ungathered`：是壞掉的輸出、記成
    `bad_output`，不是舊版，也不當成「整天都收集得到」。"""
    import _lib_tool_fault
    head = _WHOLE_SV_HEAD.replace('"ungathered": [], ', '' if ungathered == "missing"
                                  else f'"ungathered": {ungathered}, ')
    fake = _old_da_guard(tmp_path, head + '"tenants": {"t": {"schedules": {}, "unserved_thresholds": {}}}}')
    _lib_tool_fault.clear()
    try:
        with pytest.raises(tv.ServedValuesError) as ei:
            tv.load_served_schedules(tmp_path, binary=fake)
        assert ei.value.broken and not ei.value.stale, ei.value
        assert _lib_tool_fault.records() == [
            _lib_tool_fault.ToolFault("da-guard", "served-values", "bad_output")]
    finally:
        _lib_tool_fault.clear()
    # control: the same document with a well-formed `ungathered` is read.
    ok = _WHOLE_SV_HEAD.replace('"ungathered": [], ', '"ungathered": [{"from": "01:00", "to": "03:00", "error": "e"}], ')
    got = tv.load_served_schedules(tmp_path, binary=_old_da_guard(
        tmp_path, ok + '"tenants": {"t": {"schedules": {}, "unserved_thresholds": null}}}'))
    assert got.ungathered == (tv.UngatheredPart("01:00", "03:00", "e"),)


def test_served_schedules_carry_the_days_unserved_thresholds(tmp_path, da_guard):
    """#4073：`unserved_thresholds` 是整天任一段都沒送出的門檻鍵，值照寫法；只在某時窗送出的
    鍵不在其中，`_` 鍵也不在。`--at` 落在時窗內外結果相同。"""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  redis_memory: 90\n  mysql_connections: 80\n",
        "tenant-a.yaml": ("tenants:\n  tenant-a:\n    redis_memory: disable\n"
                          "    mysql_connections:\n      default: disable\n      overrides:\n"
                          "        - window: \"02:00-03:00\"\n          value: \"60\"\n"
                          "    _namespaces: [\"a\"]\n"),
    })
    for at in ("2026-07-01T02:30:00Z", "2026-07-01T12:00:00Z"):
        day = tv.load_served_schedules(conf_d, at=at, binary=da_guard)
        assert day.unserved_thresholds == {"tenant-a": {"redis_memory": "disable"}}, (at, day)


@pytest.mark.parametrize("ungathered,unserved,ok", [
    ("[]", "{}", True),
    ('[{"from": "01:00", "to": "03:00", "error": "e"}]', "null", True),
    ("[]", "null", False),
    ('[{"from": "01:00", "to": "03:00", "error": "e"}]', "{}", False),
    ("[]", "[]", False),
], ids=["set", "null-ungathered", "null-gathered", "set-ungathered", "list"])
def test_unserved_thresholds_follow_ungathered(tmp_path, ungathered, unserved, ok):
    """#4073：`unserved_thresholds` 只在 `ungathered` 非空時是 null（那段送出什麼無從得知），
    否則是 object。對不上就是壞掉的輸出（broken），不是「沒有鍵」：null 不能讀成空集合。"""
    head = _WHOLE_SV_HEAD.replace('"ungathered": [], ', f'"ungathered": {ungathered}, ')
    fake = _old_da_guard(tmp_path, head + '"tenants": {"t": {"schedules": {}, "unserved_thresholds": '
                         + unserved + '}}}')
    if ok:
        got = tv.load_served_schedules(tmp_path, binary=fake)
        assert got.unserved_thresholds == {"t": json.loads(unserved)}, got
        return
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_schedules(tmp_path, binary=fake)
    assert ei.value.broken and not ei.value.stale, ei.value


def test_served_schedules_judge_expiry_at_the_given_instant(tmp_path, da_guard):
    """`at` 有傳給 da-guard：`expires:` 落在兩個 `at` 之間時，`expired` 與整天的值隨 `at` 不同
    （時刻只在這裡起作用，#3877）。"""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  redis_memory: 90\n",
        "tenant-a.yaml": ("tenants:\n  tenant-a:\n    redis_memory:\n      default: \"60\"\n"
                          "      expires: \"2026-07-01T12:00:00Z\"\n"),
    })
    before = tv.load_served_schedules(conf_d, at="2026-07-01T03:00:00Z", binary=da_guard)
    after = tv.load_served_schedules(conf_d, at="2026-07-01T13:00:00Z", binary=da_guard)
    b, a = before.tenants["tenant-a"]["redis_memory"], after.tenants["tenant-a"]["redis_memory"]
    assert (b.expires, b.expired) == ("2026-07-01T12:00:00Z", False)
    assert (a.expires, a.expired) == ("2026-07-01T12:00:00Z", True)
    assert [s.value for s in b.segments] == [60.0] and [s.value for s in a.segments] == [90.0]


def test_served_schedules_refuse_a_document_with_instant_fields(tmp_path):
    """`--schedules-only` 的租戶只有 `schedules` 與 `unserved_thresholds`；帶了在單一時刻讀的
    欄位就不是它的輸出。"""
    fake = _old_da_guard(tmp_path, _ARGV_DOC)
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_schedules(tmp_path, binary=fake)
    assert ei.value.binary_fault and "not the day alone" in str(ei.value)


def test_a_field_name_da_guard_wrote_is_counted_not_named(tmp_path):
    """#3961: a refusal about a document's fields gives counts, not the names
    it found — `key_checks[i]` and a `--schedules-only` tenant alike."""
    rec = {"kind": "renamed", "key": "k", "head": "k", "replacement_head": "k2", "reason": "r",
           _CANARY: 1}
    with pytest.raises(TypeError) as ei:
        tv._key_checks([rec])
    assert "has 1 other(s)" in str(ei.value) and _CANARY not in str(ei.value), ei.value
    doc = json.loads(_ARGV_DOC)
    doc["tenants"]["t"] = {"schedules": {}, "unserved_thresholds": {}, _CANARY: 1}
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_schedules(tmp_path, binary=_old_da_guard(tmp_path, json.dumps(doc)))
    assert "not the day alone: 1 other field(s)" in str(ei.value), ei.value
    assert _CANARY not in str(ei.value), ei.value


def test_da_guard_without_schedules_only_is_named_as_too_old(tmp_path):
    """不認得 --schedules-only 的 da-guard（Go flag：exit 2，`-h` 亦然）指出要升級。"""
    require_shebang_scripts()  # the stand-in da-guard is a `#!` script
    fake = tmp_path / "pre-3877-da-guard"
    fake.write_text("#!/bin/sh\necho 'flag provided but not defined: -schedules-only' >&2\nexit 2\n",
                    encoding="utf-8")
    fake.chmod(0o755)
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_schedules(tmp_path, binary=str(fake))
    assert ei.value.stale and "older than this tool: upgrade or rebuild it" in str(ei.value)


def test_da_guard_without_config_facts_is_named_as_too_old(tmp_path):
    """#3918：不認得 --config-facts 的 da-guard（Go flag：exit 2，`-h` 亦然）指出要升級。"""
    require_shebang_scripts()  # the stand-in da-guard is a `#!` script
    fake = tmp_path / "pre-3918-da-guard"
    fake.write_text("#!/bin/sh\necho 'flag provided but not defined: -config-facts' >&2\nexit 2\n",
                    encoding="utf-8")
    fake.chmod(0o755)
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_facts(tmp_path, binary=str(fake))
    assert ei.value.stale and "older than this tool: upgrade or rebuild it" in str(ei.value)


def test_served_facts_refuse_another_modes_document(tmp_path):
    """`--config-facts` 的租戶只有不讀時刻的欄位；一般模式的文件（帶 `values` 等）不是它的輸出。"""
    fake = _old_da_guard(tmp_path, _ARGV_DOC)
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_facts(tmp_path, binary=fake)
    assert ei.value.binary_fault and "not a --config-facts tenant" in str(ei.value)


@pytest.mark.parametrize("kinds, ok", [
    (["mariadb", "redis"], True), ([], True),
    ("mariadb", False), (None, False), (["mariadb", 1], False), ({"mariadb": True}, False),
], ids=["list", "empty-list", "string", "null", "non-string-item", "mapping"])
def test_served_facts_refuse_expected_exporters_not_of_their_shape(tmp_path, kinds, ok):
    """#4097：`expected_exporters` 必須是字串列表。少了這道檢查，`tuple("mariadb")` 會把一個
    字串讀成七個單字元的種類、`tuple({...})` 讀成鍵名，下游拿它判「宣告了哪些 exporter」。"""
    doc = {"schema": tv.SERVED_VALUES_SCHEMA, "config_hash": None, "parse_failed": [], "skipped": [],
           "unreadable": [], "unread_keys": [], "root_defaults_refused": [],
           "severity_dedup_problems": [], "severity_dedup_schedules": [],
           "tenants": {"t": {"custom_alerts": [], "custom_alerts_finding": None, "metadata": {},
                             "expected_exporters": kinds, "severity_dedup": "enable",
                             "namespaces": ["t"]}}}
    fake = _old_da_guard(tmp_path, json.dumps(doc))
    if ok:
        assert tv.load_served_facts(tmp_path, binary=fake).tenants["t"].expected_exporters == tuple(kinds)
        return
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_facts(tmp_path, binary=fake)
    assert ei.value.broken and "expected_exporters is not a list of strings" in str(ei.value), ei.value


@pytest.mark.parametrize("fields, ok", [
    ({"severity_dedup_problems": [], "severity_dedup_schedules": []}, True),
    ({"severity_dedup_problems": [{"file": "t.yaml", "layer": "tenant", "owner": "t", "problem": "p",
                                   "value": "no"}],
      "severity_dedup_schedules": [{"file": "t.yaml", "section": "tenants", "owner": "t"}]}, True),
    ({"severity_dedup_schedules": []}, False),
    ({"severity_dedup_problems": [], "severity_dedup_schedules": None}, False),
    ({"severity_dedup_problems": [{"file": "t.yaml", "layer": "root", "owner": "t", "problem": "p",
                                   "value": "no"}], "severity_dedup_schedules": []}, False),
    ({"severity_dedup_problems": [], "severity_dedup_schedules": [{"file": "t.yaml", "section": 1,
                                                                   "owner": "t"}]}, False),
], ids=["empty", "one-each", "missing", "null", "unknown-layer", "non-string"])
def test_served_facts_refuse_severity_dedup_fields_not_of_their_shape(tmp_path, fields, ok):
    """#4535：`severity_dedup_problems` / `severity_dedup_schedules` 是 v7 的必備欄位，取代
    已退場的 `da-guard severity-dedup`；缺欄位或形狀不對都是壞輸出（broken），不能當成「沒有問題」讀。"""
    doc = {"schema": tv.SERVED_VALUES_SCHEMA, "config_hash": None, "parse_failed": [], "skipped": [],
           "unreadable": [], "unread_keys": [], "root_defaults_refused": [], **fields,
           "tenants": {"t": {"custom_alerts": [], "custom_alerts_finding": None, "metadata": {},
                             "expected_exporters": [], "severity_dedup": "disable",
                             "namespaces": []}}}
    fake = _old_da_guard(tmp_path, json.dumps(doc))
    if ok:
        facts = tv.load_served_facts(tmp_path, binary=fake)
        assert facts.tenants["t"].severity_dedup == "disable"
        assert len(facts.severity_dedup_problems) == len(fields["severity_dedup_problems"])
        assert len(facts.severity_dedup_schedules) == len(fields["severity_dedup_schedules"])
        return
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_facts(tmp_path, binary=fake)
    assert ei.value.broken and "severity_dedup_problems / severity_dedup_schedules" in str(ei.value), ei.value


def test_served_facts_refuse_an_unknown_severity_dedup_mode(tmp_path):
    """租戶的 `severity_dedup` 只有 enable／disable；其他值是壞輸出。"""
    doc = {"schema": tv.SERVED_VALUES_SCHEMA, "config_hash": None, "parse_failed": [], "skipped": [],
           "unreadable": [], "unread_keys": [], "root_defaults_refused": [],
           "severity_dedup_problems": [], "severity_dedup_schedules": [],
           "tenants": {"t": {"custom_alerts": [], "custom_alerts_finding": None, "metadata": {},
                             "expected_exporters": [], "severity_dedup": "maybe",
                             "namespaces": []}}}
    fake = _old_da_guard(tmp_path, json.dumps(doc))
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_facts(tmp_path, binary=fake)
    assert ei.value.broken and "neither enable nor disable" in str(ei.value), ei.value


@pytest.mark.parametrize("namespaces, ok", [(["a", "b"], True), ("shop", False), (None, False)])
def test_served_facts_refuse_namespaces_not_of_their_shape(tmp_path, namespaces, ok):
    """#5327：字串會被 `tuple()` 拆成單字元的 namespace，下游拿它判哪些序列是租戶的。"""
    doc = {"schema": tv.SERVED_VALUES_SCHEMA, "config_hash": None, "parse_failed": [], "skipped": [],
           "unreadable": [], "unread_keys": [], "root_defaults_refused": [],
           "severity_dedup_problems": [], "severity_dedup_schedules": [],
           "tenants": {"t": {"custom_alerts": [], "custom_alerts_finding": None, "metadata": {},
                             "expected_exporters": [], "severity_dedup": "enable",
                             "namespaces": namespaces}}}
    fake = _old_da_guard(tmp_path, json.dumps(doc))
    if ok:
        assert tv.load_served_facts(tmp_path, binary=fake).tenants["t"].namespaces == ("a", "b")
        return
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_facts(tmp_path, binary=fake)
    assert ei.value.broken and "namespaces is not a list of strings" in str(ei.value), ei.value


def test_whole_served_facts_raises_what_a_whole_reading_raises(tmp_path, da_guard):
    """#4535：產生器只讀一次（partial），投遞檢查要的是整棵樹的答案；`whole_served_facts` 對
    有檔被丟掉的讀數 raise 與 `partial=False` 同一個 `ParseFailedError`，沒有就原樣交回。"""
    conf_d = _tree(tmp_path, {"ta.yaml": "tenants:\n  ta:\n    cpu: 1\n",
                              "tb.yaml": "tenants:\n  tb: [not, a, mapping]\n"})
    partial = tv.load_served_facts(conf_d, binary=da_guard, partial=True)
    with pytest.raises(tv.ParseFailedError) as whole:
        tv.load_served_facts(conf_d, binary=da_guard)
    with pytest.raises(tv.ParseFailedError) as ours:
        tv.whole_served_facts(partial, conf_d)
    assert str(ours.value) == str(whole.value) and ours.value.parse_failed == whole.value.parse_failed == ["tb.yaml"]
    clean = partial._replace(parse_failed=(), unreadable=())
    assert tv.whole_served_facts(clean, conf_d) is clean


def test_served_facts_read_what_the_default_mode_reads(tmp_path, da_guard):
    """#3918：`load_served_facts` 的每個欄位，等於 `load_served_tree` 在 Gather 得起來時讀到的
    （custom alerts、`values["_metadata"]`、`values["_expected_exporters"]`（#4097）、`routing`（#4109）
    與 `values["_severity_dedup"]`（#4535）），含解碼失敗的 `_custom_alerts`。"""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  redis_memory: 90\n",
        "tc.yaml": ("tenants:\n  tc:\n    _metadata:\n      owner: team-c\n    _expected_exporters: [mariadb, redis]\n    _custom_alerts:\n"
                    "      - recipe: threshold\n        name: q_high\n        metric: q_high_depth\n"
                    "        op: \">\"\n        window: 5m\n        threshold: \"1000:warning\"\n"),
        "tbad.yaml": "tenants:\n  tbad:\n    _custom_alerts: \"oops\"\n    _severity_dedup: disable\n",
        "tr.yaml": ("tenants:\n  tr:\n    _routing:\n      receiver:\n        type: webhook\n"
                    "        url: \"https://hooks.example.com/tr\"\n"),
    })
    facts = tv.load_served_facts(conf_d, binary=da_guard).tenants
    full = tv.load_served_tree(conf_d, binary=da_guard).tenants
    assert sorted(facts) == sorted(full) == ["tbad", "tc", "tr"]
    for t, v in full.items():
        assert facts[t] == tv.TenantFacts(v.custom_alerts, v.custom_alerts_error,
                                          v.custom_alerts_finding, v.values["_metadata"], v.routing,
                                          tuple(v.values["_expected_exporters"]), v.values["_severity_dedup"],
                                          facts[t].namespaces), t
    assert facts["tbad"].custom_alerts_error and facts["tc"].metadata["owner"] == "team-c"
    assert facts["tc"].expected_exporters == ("mariadb", "redis") and facts["tbad"].expected_exporters == ()
    assert "db_type" not in facts["tc"].metadata
    assert facts["tbad"].severity_dedup == "disable" and facts["tc"].severity_dedup == "enable"
    assert facts["tr"].routing["receiver"]["url"] == "https://hooks.example.com/tr" and facts["tc"].routing is None


def test_a_retired_spelling_is_found_through_the_exporters_rule(tmp_path, da_guard):
    """舊拼法寫的 key 照 exporter 的規則（`key_spellings`，#3556）找得到；Python 端
    沒有別名表，served-values 也不再給一份。"""
    conf_d = _tree(tmp_path, _SCHEDULED)
    tree = tv.load_served_tree(conf_d, binary=da_guard, schedules=True)
    assert "aliases" not in tv.ServedTree._fields
    canon = tv.key_spellings(["mysql_cpu"], binary=da_guard).canonical("mysql_cpu")
    assert canon != "mysql_cpu"
    assert tree.tenants["tenant-a"].values[canon] == 44
    assert "mysql_cpu" not in tree.tenants["tenant-a"].schedules
    assert canon in tree.tenants["tenant-a"].schedules


def _old_da_guard(tmp_path: Path, doc: str) -> str:
    require_shebang_scripts()  # the stand-in da-guard is a `#!` script
    fake = tmp_path / "old-da-guard"
    fake.write_text(f"#!/bin/sh\necho '{doc}'\n", encoding="utf-8")
    fake.chmod(0o755)
    return str(fake)


@pytest.mark.parametrize("raw, want", [
    ('{"at": "", "tenants": []}', None),
    ('{"at": "2030-01-01T00:00:00Z", "tenants": ["t"]}', tv.NextExpiry("2030-01-01T00:00:00Z", ("t",))),
    ('{"at": "2030-01-01T00:00:00Z", "tenants": []}', "refused"),
    ('{"at": "", "tenants": ["t"]}', "refused"),
    ('{"at": "2030-01-01T00:00:00Z", "tenants": "t"}', "refused"),
    ('null', "refused"),
], ids=["none", "one", "no-tenants", "no-instant", "string", "null"])
def test_next_expiry_is_an_instant_and_who_changes_or_neither(tmp_path, raw, want):
    """#3802：下一個到期時刻與那時會變的租戶要嘛都有、要嘛都沒有；別的形狀是壞輸出，
    不能讀成「之後不會再變」。"""
    doc = _WHOLE_SV_HEAD.replace('{"at": "", "tenants": []}', raw) + '"tenants": {}}'
    fake = _old_da_guard(tmp_path, doc)
    if want != "refused":
        assert tv.load_served_schedules(tmp_path, binary=fake).next_expiry == want
        return
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_schedules(tmp_path, binary=fake)
    assert ei.value.broken, ei.value


def test_output_without_schedules_is_refused(tmp_path):
    fake = _old_da_guard(tmp_path, '{"schema": "' + tv.SERVED_VALUES_SCHEMA + '", "config_hash": null, "at": "x", "parse_failed": [], "skipped": [], "unreadable": [], '
                                   '"aliases": {}, "root_defaults_refused": [], "tenants": {"t": {"values": {}, "severities": {}, '
                                   '"series": {}, "unserved": {}, "dropped": {}, "state_filters": {}, "time_boxes": {}, "keys": {}, "key_checks": [], "custom_alert_rows": 0, "custom_alerts": [], "custom_alerts_finding": null}}}')
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_tree(tmp_path, binary=fake, schedules=True)
    assert "schedules" in str(ei.value)
    assert ei.value.broken and not ei.value.stale, ei.value


def test_output_without_series_is_refused(tmp_path):
    """#2750：da-guard 的輸出沒有 series → 不當成「沒有 series」讀；這支工具讀的 schema
    缺它是壞掉的輸出（#3703：較舊的形狀由 schema 指出）。"""
    fake = _old_da_guard(tmp_path, '{"schema": "' + tv.SERVED_VALUES_SCHEMA + '", "config_hash": null, "at": "x", "parse_failed": [], "skipped": [], "unreadable": [], '
                                   '"aliases": {}, "root_defaults_refused": [], "tenants": {"t": {"values": {}, "severities": {}, '
                                   '"unserved": {}, "dropped": {}, "state_filters": {}, "time_boxes": {}, "keys": {}, "key_checks": [], "custom_alert_rows": 0, "custom_alerts": [], "custom_alerts_finding": null}}}')
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_tree(tmp_path, binary=fake)
    assert "series" in str(ei.value) and ei.value.binary_fault
    assert ei.value.broken and not ei.value.stale, ei.value


def test_schedules_are_asked_for_only_on_request(tmp_path, da_guard):
    """不帶 schedules=True 時不傳 --schedules：schedules 為 None，其餘讀數與帶旗標時相同。"""
    conf_d = _tree(tmp_path, _SCHEDULED)
    plain = tv.load_served_tree(conf_d, at="2026-07-01T03:00:00Z", binary=da_guard)
    full = tv.load_served_tree(conf_d, at="2026-07-01T03:00:00Z", binary=da_guard, schedules=True)
    assert all(t.schedules is None for t in plain.tenants.values())
    assert all(t.schedules for t in full.tenants.values())
    assert {k: t._replace(schedules=None) for k, t in full.tenants.items()} == plain.tenants


def test_output_without_schedules_is_fine_when_not_asked_for(tmp_path):
    fake = _old_da_guard(tmp_path, '{"schema": "' + tv.SERVED_VALUES_SCHEMA + '", "config_hash": null, "at": "x", "parse_failed": [], "skipped": [], "unreadable": [], '
                                   '"aliases": {}, "root_defaults_refused": [], "tenants": {"t": {"values": {}, "severities": {}, '
                                   '"series": {}, "unserved": {}, "dropped": {}, "state_filters": {}, "time_boxes": {}, "keys": {}, "key_checks": [], "custom_alert_rows": 0, "custom_alerts": [], "custom_alerts_finding": null}}}')
    assert tv.load_served_values(tmp_path, binary=fake)["t"].schedules is None


_WHOLE_SV_HEAD = ('{"schema": "' + tv.SERVED_VALUES_SCHEMA + '", "config_hash": null, "at": "x", "parse_failed": [], "skipped": [], '
            '"unreadable": [], "aliases": {}, "root_defaults_refused": [], "ungathered": [], "next_expiry": {"at": "", "tenants": []}, ')
_WHOLE_SV_TENANT = ('"values": {}, "severities": {}, "series": {}, "unserved": {}, "dropped": {}, '
              '"state_filters": {}, "time_boxes": {}, "keys": {}, "key_checks": [], "custom_alert_rows": 0, "custom_alerts": [], "custom_alerts_finding": null')


@pytest.mark.parametrize("load,tenants", [
    (tv.load_served_tree, '[]'),
    (tv.load_served_tree, '{"t": []}'),
    (tv.load_served_tree, '{"t": {' + _WHOLE_SV_TENANT.replace('"severities": {}, ', '') + '}}'),
    (tv.load_served_tree, '{"t": {' + _WHOLE_SV_TENANT.replace('"unserved": {}', '"unserved": 1') + '}}'),
    (tv.load_served_tree, '{"t": {' + _WHOLE_SV_TENANT.replace('"dropped": {}', '"dropped": []') + '}}'),
    (tv.load_served_tree, '{"t": {' + _WHOLE_SV_TENANT + ', "custom_alerts": 1}}'),
    (tv.load_served_schedules, '[]'),
    (tv.load_served_schedules, '{"t": "x"}'),
], ids=["tree-list", "tree-tenant-list", "no-severities", "unserved", "dropped",
        "custom-alerts", "schedules-list", "schedules-tenant-str"])
def test_a_document_wrong_inside_is_broken_output_and_recorded(tmp_path, load, tenants):
    """#3862: served-values' document right outside (schema, fields) but
    wrong inside — `tenants` not an object of objects, a field of a tenant
    missing or of another shape — is da-guard's broken output, recorded as
    `bad_output`: never an AttributeError / TypeError / KeyError a caller
    may take for a reading it can skip."""
    import _lib_tool_fault
    fake = _old_da_guard(tmp_path, _WHOLE_SV_HEAD + '"tenants": ' + tenants + '}')
    _lib_tool_fault.clear()
    try:
        with pytest.raises(tv.ServedValuesError) as ei:
            load(tmp_path, binary=fake)
        assert ei.value.broken and not ei.value.stale, ei.value
        assert _lib_tool_fault.records() == [
            _lib_tool_fault.ToolFault("da-guard", "served-values", "bad_output")]
    finally:
        _lib_tool_fault.clear()


_ARGV_DOC = ('{"schema": "' + tv.SERVED_VALUES_SCHEMA + '", "config_hash": null, "at": "x", "parse_failed": [], "skipped": [], "unreadable": [], "aliases": {}, "root_defaults_refused": [], "ungathered": [], "next_expiry": {"at": "", "tenants": []}, '
             '"tenants": {"t": {"values": {}, "severities": {}, "series": {}, "unserved": {}, '
             '"dropped": {}, "schedules": {}, "state_filters": {}, "time_boxes": {}, "keys": {}, "key_checks": [], "custom_alert_rows": 0, "custom_alerts": [], "custom_alerts_finding": null}}}')


@pytest.mark.parametrize("asked", [False, True])
def test_schedules_flag_is_passed_only_when_asked_for(tmp_path, asked):
    """假 da-guard 把 argv 逐行寫進檔案：schedules=False 時不帶 --schedules，True 時帶。"""
    require_shebang_scripts()  # the stand-in da-guard is a `#!` script
    argv = tmp_path / "argv"
    fake = tmp_path / "argv-da-guard"
    fake.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" > '{argv}'\necho '{_ARGV_DOC}'\n", encoding="utf-8")
    fake.chmod(0o755)
    tv.load_served_tree(tmp_path, at="2026-07-01T03:00:00Z", binary=str(fake), schedules=asked)
    got = argv.read_text(encoding="utf-8").splitlines()
    assert got[0] == tv.SUBCOMMAND and "--config-dir" in got  # 確定讀到的是這次的 argv
    assert ("--schedules" in got) is asked


def test_da_guard_without_the_schedules_flag_is_named_as_too_old(tmp_path):
    """舊版 da-guard 不認得 --schedules（Go flag：exit 2）：錯誤訊息與其他缺欄位時一樣指出要升級。"""
    require_shebang_scripts()  # the stand-in da-guard is a `#!` script
    fake = tmp_path / "pre-schedules-da-guard"
    fake.write_text("#!/bin/sh\necho 'flag provided but not defined: -schedules' >&2\nexit 2\n",
                    encoding="utf-8")
    fake.chmod(0o755)
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_tree(tmp_path, binary=str(fake), schedules=True)
    assert ei.value.returncode == 2
    assert "older than this tool: upgrade or rebuild it" in str(ei.value)
    assert ei.value.stale and ei.value.binary_fault
    # 其他 exit 2（同一組 argv 加 `-h` 回 0 的 da-guard：認得子命令與旗標）不被說成「太舊」
    # ——判定看 `-h` 的結束碼，不看 stderr 的字（#2725）。
    other = tmp_path / "other-da-guard"
    other.write_text('#!/bin/sh\nfor a in "$@"; do [ "$a" = -h ] && exit 0; done\n'
                     "echo 'flag provided but not defined: -schedules' >&2\nexit 2\n",
                     encoding="utf-8")
    other.chmod(0o755)
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_tree(tmp_path, binary=str(other), schedules=True)
    assert "older than this tool" not in str(ei.value)
    assert not ei.value.binary_fault


# ── load_key_refs（#1822）─────────────────────────────────────────────────


def test_load_key_refs_names_every_spelling_the_exporter_assigns(tmp_path, da_guard):
    """legacy alias、`_critical`、維度鍵都由 exporter 判給 canonical metric；Python 不鏡射。"""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_threads_running: 30\n",
        "t1.yaml": "tenants:\n  t1:\n    mysql_cpu: \"50\"\n    mysql_cpu_util: 1\n",
        "t2.yaml": "tenants:\n  t2:\n    mysql_cpu_critical: \"90\"\n    mysql_cpu{db='a'}: \"5\"\n",
    })
    tree = tv.load_key_refs(conf_d, ["mysql_threads_running"], binary=da_guard)
    assert tree.parse_failed == [] and tree.unreadable == [] and tree.unscanned == []
    assert [(r.file, r.owner, r.key) for r in tree.refs["mysql_threads_running"]] == [
        ("_defaults.yaml", "", "mysql_threads_running"),
        ("t1.yaml", "t1", "mysql_cpu"),
        ("t2.yaml", "t2", "mysql_cpu_critical"),
        ("t2.yaml", "t2", "mysql_cpu{db='a'}"),
    ]


def test_load_key_refs_returns_dropped_files_instead_of_raising(tmp_path, da_guard):
    """exit 3：exporter 丟掉的檔是呼叫端要讀的答案，不 raise ParseFailedError；stderr 整份保留。"""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_threads_running: 30\noptional_overrides: 5\n",
        "t2.yaml": "tenants:\n  t2:\n    mysql_threads_running: \"40\"\n",
    })
    tree = tv.load_key_refs(conf_d, ["mysql_threads_running"], binary=da_guard)
    assert tree.parse_failed == ["_defaults.yaml"]
    assert [r.file for r in tree.refs["mysql_threads_running"]] == ["t2.yaml"]
    assert any("cannot unmarshal" in ln for ln in tree.stderr_lines), tree.stderr_lines


def test_load_key_refs_from_a_da_guard_without_the_subcommand_is_stale(tmp_path):
    """沒有 key-refs 的舊 da-guard（exit 2，`-h` 也 exit 2）被說成太舊，不是樹的錯。"""
    require_shebang_scripts()  # the stand-in da-guard below is a `#!` script
    fake = tmp_path / "old-da-guard"
    fake.write_text("#!/bin/sh\necho 'unexpected argument' >&2\nexit 2\n", encoding="utf-8")
    fake.chmod(0o755)
    with pytest.raises(tv.KeyRefsError) as ei:
        tv.load_key_refs(tmp_path, ["m"], binary=str(fake))
    assert ei.value.stale and ei.value.binary_fault
    assert ei.value.stderr_lines == ["unexpected argument"]


# ── load_custom_alert_pack（#3229）──────────────────────────────────────────

def test_load_custom_alert_pack_reads_the_pack_and_what_it_does_not_compile(tmp_path, da_guard):
    conf_d = _tree(tmp_path, {
        "t.yaml": "tenants:\n  t:\n    _custom_alerts:\n"
                  "      - {recipe: threshold, name: a, metric: m1, op: '>', window: 5m, threshold: '1'}\n"
                  "      - {recipe: threshold, name: b, metric: 'no-dash', op: '>', window: 5m, threshold: '1'}\n",
    })
    pack = tv.load_custom_alert_pack(conf_d, binary=da_guard)
    assert pack.shapes == 1 and [g["name"] for g in pack.groups][-1] == "custom-alerts"
    assert [(e.tenant, e.index, e.name, e.status) for e in pack.not_compiled] == [("t", 1, "b", "rejected")]
    assert pack.block_errors == {} and pack.lifecycle == [] and pack.parse_failed == []


def _fake_pack_binary(tmp_path, doc: dict):
    require_shebang_scripts()  # the stand-in da-guard below is a `#!` script
    out = tmp_path / "doc.json"
    out.write_text(json.dumps(doc), encoding="utf-8")
    fake = tmp_path / "fake-da-guard"
    fake.write_text(f"#!/bin/sh\ncat '{out}'\n", encoding="utf-8")
    fake.chmod(0o755)
    return str(fake)


_PACK_DOC = {"schema": tv.CUSTOM_ALERT_PACK_SCHEMA, "config_hash": None, "groups": [], "shapes": 0, "not_compiled": [],
             "rules_yaml": "groups: []\n", "compiler_version": "v2.9.0", "semantics": 1,
             "block_errors": {}, "lifecycle": [], "parse_failed": [], "skipped": [], "unreadable": []}


@pytest.mark.parametrize("field,bad", [
    ("block_errors", ["t"]),                                              # not a mapping
    ("lifecycle", [{"recipe": "rate", "status": "eol", "tenants": "ab"}]),  # a string, not a list
    ("shapes", "1"),
    ("not_compiled", [{"tenant": "t", "index": 0, "name": "a", "status": "served", "reason": "",
                       "unsupported": False, "recipe": "", "metric": ""}]),
    ("not_compiled", [{"tenant": "t", "index": 0, "name": "a", "status": "rejected", "reason": "",
                       "unsupported": "yes", "recipe": "", "metric": ""}]),
    ("not_compiled", [{"tenant": "t", "index": 0, "name": "a", "status": "rejected", "reason": "",
                       "unsupported": True, "recipe": None, "metric": ""}]),
    ("rules_yaml", ["groups: []"]),                                        # not a text
    ("rules_yaml", ""),                                                    # no rule file
    ("compiler_version", "v2.9.0\n# injected"),                           # would break out of its header line
    ("compiler_version", ""),
    ("semantics", 0),                                                      # 0 is "not recorded" to the pack's readers
    ("semantics", "1"),
])
def test_load_custom_alert_pack_refuses_a_document_not_of_its_shape(tmp_path, field, bad):
    """A field not of its shape is output that is not da-guard's (`broken`),
    never a traceback, nor a string split into tenant names."""
    binary = _fake_pack_binary(tmp_path, dict(_PACK_DOC, **{field: bad}))
    with pytest.raises(tv.CustomAlertPackError) as ei:
        tv.load_custom_alert_pack(tmp_path, binary=binary)
    assert ei.value.broken, ei.value
    # control: the same document with the field of its shape is read.
    assert tv.load_custom_alert_pack(tmp_path, binary=_fake_pack_binary(tmp_path, _PACK_DOC)).shapes == 0


@pytest.mark.parametrize("field", ["compiler_version", "semantics"])
def test_a_pack_document_without_a_field_this_tool_reads_names_the_binary_as_older(tmp_path, field):
    """`compiler_version` and `semantics` (what the pack's header
    records, #4276 follow-up) are fields every da-guard of this tool's version
    writes; a document without one is an older binary, said so — not broken
    output."""
    doc = {k: v for k, v in _PACK_DOC.items() if k != field}
    with pytest.raises(tv.CustomAlertPackError) as ei:
        tv.load_custom_alert_pack(tmp_path, binary=_fake_pack_binary(tmp_path, doc))
    assert ei.value.stale and not ei.value.broken, ei.value


@pytest.mark.parametrize("schema", tv.CUSTOM_ALERT_PACK_OLDER_SCHEMAS)
def test_a_pack_document_of_a_schema_before_names_the_binary_as_older(tmp_path, schema):
    doc = dict(_PACK_DOC, schema=schema)
    with pytest.raises(tv.CustomAlertPackError) as ei:
        tv.load_custom_alert_pack(tmp_path, binary=_fake_pack_binary(tmp_path, doc))
    assert ei.value.stale and not ei.value.broken, ei.value


# ── ADR-204：schema 與 state_filters ────────────────────────────────────────

_SV_HEAD = '{"at": "x", "parse_failed": [], "skipped": [], "unreadable": [], "aliases": {}, "root_defaults_refused": [], '
_SV_TENANT = '"values": {}, "severities": {}, "series": {}, "unserved": {}, "dropped": {}, "time_boxes": {}, "keys": {}, "key_checks": [], "custom_alert_rows": 0, "custom_alerts": [], "custom_alerts_finding": null'


def _sv_doc(schema: str | None, tenant_extra: str = ', "state_filters": {}') -> str:
    head = _SV_HEAD if schema is None else _SV_HEAD.replace('{', '{"schema": "%s", "config_hash": null, ' % schema, 1)
    return head + '"tenants": {"t": {' + _SV_TENANT + tenant_extra + '}}}'


def test_real_da_guard_names_the_schema_this_reader_reads(tmp_path, da_guard):
    """真的 da-guard 寫的 schema 就是讀取端認的那個；不一致時讀取本身就會 raise。"""
    conf_d = _tree(tmp_path, {"t.yaml": "tenants:\n  t:\n    _silent_mode: disable\n"})
    proc = subprocess.run([da_guard, "served-values", "--config-dir", str(conf_d)],
                          capture_output=True, text=True, encoding="utf-8", check=True, timeout=120)
    assert json.loads(proc.stdout)["schema"] == tv.SERVED_VALUES_SCHEMA == "da-guard.served-values/v9"
    assert tv.load_served_values(conf_d, binary=da_guard)["t"].state_filters == {}


def test_output_without_schema_is_refused_as_older(tmp_path):
    """沒有 schema 的文件來自早於 ADR-204 的 da-guard：raise 並指出要升級，不靜默照舊讀。"""
    fake = _old_da_guard(tmp_path, _sv_doc(None))
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_tree(tmp_path, binary=fake)
    assert "'schema'" in str(ei.value)
    assert "older than this tool: upgrade or rebuild it" in str(ei.value)
    assert ei.value.stale and ei.value.binary_fault


def test_output_with_an_unknown_schema_is_refused(tmp_path):
    """認不得的 schema（例如未來的版本）：raise 並寫出兩個值，不當成舊版、也不照現在的讀。"""
    fake = _old_da_guard(tmp_path, _sv_doc("da-guard.served-values/v99"))
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_tree(tmp_path, binary=fake)
    msg = str(ei.value)
    assert "da-guard.served-values/v99" in msg and tv.SERVED_VALUES_SCHEMA in msg
    assert "older than this tool" not in msg
    assert ei.value.binary_fault and not ei.value.stale


# A literal, not SERVED_VALUES_OLDER_SCHEMAS: emptying that tuple must turn
# these cells red, not leave nothing to parametrize over.
@pytest.mark.parametrize("schema", ["da-guard.served-values/v1", "da-guard.served-values/v2",
                                    "da-guard.served-values/v3", "da-guard.served-values/v4",
                                    "da-guard.served-values/v5", "da-guard.served-values/v6"])
@pytest.mark.parametrize("load", [tv.load_served_tree, tv.load_served_schedules])
def test_output_with_an_older_schema_is_refused_as_older(tmp_path, schema, load):
    """#3703：較舊的 schema（v1：key_checks 是引用鍵的整句；v2：schedules 旁沒有
    `ungathered`，#3991；v3：`--schedules-only` 的租戶沒有 `unserved_thresholds`，#4073；v4：`--config-facts` 的租戶沒有 `routing`，#4109；v5：宣告的 exporter kind 還在 `_metadata.db_type`、沒有 `_expected_exporters`，#4097）一律由 schema 本身指出要升級
    da-guard——stale、不是 broken，訊息寫出兩個值；不逐一辨認舊形狀。文件其餘部分照
    這支工具讀的形狀寫，證明判定只來自 schema。"""
    assert tv.SERVED_VALUES_SCHEMA not in tv.SERVED_VALUES_OLDER_SCHEMAS
    tenant = ', "state_filters": {}' if load is tv.load_served_tree else ''
    doc = _sv_doc(schema, tenant)
    if load is tv.load_served_schedules:
        doc = doc.replace(_SV_TENANT, '"schedules": {}, "unserved_thresholds": {}').replace(
            '"tenants"', '"ungathered": [], "next_expiry": {"at": "", "tenants": []}, "tenants"')
    fake = _old_da_guard(tmp_path, doc)
    with pytest.raises(tv.ServedValuesError) as ei:
        load(tmp_path, binary=fake)
    msg = str(ei.value)
    assert schema in msg and tv.SERVED_VALUES_SCHEMA in msg
    assert "older than this tool: upgrade or rebuild it" in msg
    assert ei.value.stale and not ei.value.broken and ei.value.binary_fault
    # control: the same document under this reader's schema is read.
    load(tmp_path, binary=_old_da_guard(tmp_path, doc.replace(schema, tv.SERVED_VALUES_SCHEMA)))


def test_control_doc_with_the_schema_is_read(tmp_path):
    """對照組：同一份文件帶對的 schema 就讀得進來，上面兩個 raise 只來自 schema。"""
    fake = _old_da_guard(tmp_path, _sv_doc(tv.SERVED_VALUES_SCHEMA,
                                          ', "state_filters": {"crashloop": {"severity": "critical"}}'))
    assert tv.load_served_values(tmp_path, binary=fake)["t"].state_filters == {"crashloop": "critical"}


@pytest.mark.parametrize("extra", [
    "",                                                    # 欄位不存在
    ', "state_filters": null',
    ', "state_filters": []',
    ', "state_filters": {"crashloop": "critical"}',
    ', "state_filters": {"crashloop": {}}',
    ', "state_filters": {"crashloop": {"severity": ""}}',
    ', "state_filters": {"crashloop": {"severity": 1}}',
], ids=["missing", "null", "list", "bare-string", "no-severity", "empty-severity", "number"])
def test_state_filters_not_of_their_shape_are_refused(tmp_path, extra):
    """帶這支工具讀的 schema 卻沒有（或寫壞）state_filters：是壞掉的輸出，不是舊版，也不當成「沒有開啟的 filter」。"""
    fake = _old_da_guard(tmp_path, _sv_doc(tv.SERVED_VALUES_SCHEMA, extra))
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_tree(tmp_path, binary=fake)
    assert "state_filters" in str(ei.value)
    assert ei.value.binary_fault and not ei.value.stale


def test_schema_refusal_exits_2_through_the_cli_decorator(tmp_path, capsys):
    """讀取端的 CLI 一律經 exit_on_served_values_error：schema 缺少或認不得都是 rc 2、一行 ERROR。"""
    for schema in (None, "da-guard.served-values/v99", *tv.SERVED_VALUES_OLDER_SCHEMAS):
        fake = _old_da_guard(tmp_path, _sv_doc(schema))

        @tv.exit_on_served_values_error
        def main():
            tv.load_served_values(tmp_path, binary=fake)

        with pytest.raises(SystemExit) as ei:
            main()
        assert ei.value.code == 2
        assert capsys.readouterr().err.startswith("ERROR: da-guard served-values exited 0 without the expected JSON")


def test_state_filter_severity_only_change_is_visible(tmp_path, da_guard):
    """ADR-204 的缺口：平台只改 state_filters 的 severity，/metrics 的 user_state_filter{severity}
    變了，served-values 的讀數也要跟著變；`_state_<filter>` 的 True/False 則兩邊相同。"""
    def tree(root: Path, sev: str) -> Path:
        return _tree(root, {
            "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\nstate_filters:\n  crashloop:\n"
                              f"    reasons: [\"CrashLoopBackOff\"]\n    severity: {sev}\n",
            "a.yaml": "tenants:\n  a:\n    mysql_connection_usage_percent: 70\n",
            "b.yaml": "tenants:\n  b:\n    _state_crashloop: disable\n",
        })
    at = "2026-07-01T03:00:00Z"
    crit = tv.load_served_values(tree(tmp_path / "c", "critical"), at=at, binary=da_guard)
    warn = tv.load_served_values(tree(tmp_path / "w", "warning"), at=at, binary=da_guard)
    assert crit["a"].values["_state_crashloop"] is True and warn["a"].values["_state_crashloop"] is True
    assert crit["a"].state_filters == {"crashloop": "critical"}
    assert warn["a"].state_filters == {"crashloop": "warning"}
    assert crit != warn
    # 對照組：關掉 filter 的租戶沒有條目，兩邊相同
    assert crit["b"].state_filters == warn["b"].state_filters == {}
    assert crit["b"].values["_state_crashloop"] is False


def test_output_without_time_boxes_is_broken(tmp_path):
    fake = _old_da_guard(tmp_path, _sv_doc(tv.SERVED_VALUES_SCHEMA).replace(', "time_boxes": {}', ''))
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_tree(tmp_path, binary=fake)
    assert "time_boxes" in str(ei.value) and ei.value.broken and not ei.value.stale


@pytest.mark.parametrize("boxes", ['[]', '{"_silent_mode": {}}', '{"_silent_mode": [{"expires": "", "expired": false}]}',
                                   '{"_silent_mode": [{"expires": "x", "expired": "no"}]}'],
                         ids=["list", "not-a-list", "empty-expires", "expired-not-bool"])
def test_time_boxes_not_of_their_shape_are_refused(tmp_path, boxes):
    doc = _sv_doc(tv.SERVED_VALUES_SCHEMA).replace('"time_boxes": {}', f'"time_boxes": {boxes}')
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_tree(tmp_path, binary=_old_da_guard(tmp_path, doc))
    assert "time_boxes" in str(ei.value) and ei.value.binary_fault and not ei.value.stale


def test_real_da_guard_reports_a_silence_time_box(tmp_path, da_guard):
    conf_d = _tree(tmp_path, {"t.yaml": "tenants:\n  t:\n    _silent_mode: {target: warning, expires: \"2027-01-01T00:00:00Z\"}\n"})
    got = tv.load_served_values(conf_d, at="2026-07-01T00:00:00Z", binary=da_guard)["t"].time_boxes
    assert got == {"_silent_mode": (tv.TimeBox("warning", "2027-01-01T00:00:00Z", False),)}


# ── ADR-205 §5：keys 與 routing ─────────────────────────────────────────

def test_output_without_keys_is_broken(tmp_path):
    """這支工具讀的 schema 卻沒有 keys：壞掉的輸出，不靜默讀成「沒有任何鍵」。"""
    fake = _old_da_guard(tmp_path, _sv_doc(tv.SERVED_VALUES_SCHEMA).replace(', "keys": {}', ''))
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_tree(tmp_path, binary=fake)
    assert "keys" in str(ei.value) and ei.value.broken and not ei.value.stale


def test_output_without_key_checks_is_broken(tmp_path):
    """這支工具讀的 schema 卻沒有 key_checks：壞掉的輸出，不靜默讀成 None（#3703）。"""
    doc = _sv_doc(tv.SERVED_VALUES_SCHEMA)
    assert tv.load_served_tree(tmp_path, binary=_old_da_guard(tmp_path, doc)).tenants["t"].key_checks == ()
    fake = _old_da_guard(tmp_path, doc.replace(', "key_checks": []', ''))
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_tree(tmp_path, binary=fake)
    assert "key_checks" in str(ei.value) and ei.value.broken and not ei.value.stale


@pytest.mark.parametrize("field", [', "custom_alert_rows": 0', ', "custom_alerts": []'],
                         ids=["custom_alert_rows", "custom_alerts"])
def test_output_without_a_custom_alert_field_is_broken(tmp_path, field):
    """這支工具讀的 schema 卻沒有 custom_alert_rows／custom_alerts：壞掉的輸出，
    不靜默讀成 None（#3961：比這兩欄舊的 da-guard 寫的是較舊的 schema）。"""
    doc = _sv_doc(tv.SERVED_VALUES_SCHEMA)
    t = tv.load_served_tree(tmp_path, binary=_old_da_guard(tmp_path, doc)).tenants["t"]
    assert (t.custom_alert_rows, t.custom_alerts) == (0, ())
    assert field in doc
    fake = _old_da_guard(tmp_path, doc.replace(field, ''))
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_tree(tmp_path, binary=fake)
    name = field.split('"')[1]
    assert name in str(ei.value) and ei.value.broken and not ei.value.stale


_CANARY = "canary text xyz!"  # not name-like: shown_value says its length, shown_key its stand-in


@pytest.mark.parametrize("tenant, change", [
    ("t", {"severities": {"k": "warning"}, "values": {"k": _CANARY}}),          # _threshold
    (_CANARY, {"severities": {"k": "warning"}, "values": {"k": "x"}}),          # the tenant id
    ("t", {"severities": {_CANARY: "warning"}}),                               # KeyError of a tree key
    ("t", {"custom_alerts": [{"index": 0, "spec": {}, "status": _CANARY, "finding": None}]}),
    ("t", {"state_filters": {_CANARY: {"severity": 1}}}),
    ("t", {"time_boxes": {"_silent_mode": [{"expires": _CANARY, "expired": "no"}]}}),
], ids=["threshold", "tenant-id", "key-error", "custom-alert-status", "state-filter", "time-box"])
def test_a_broken_document_is_reported_without_what_it_echoes_from_the_tree(tmp_path, tenant, change):
    """#3961：da-guard 回覆形狀不合時，錯誤訊息（會進產生器的 stderr 與
    `--findings-json`）只說位置與型別，不原樣帶出文件裡來自 conf.d 的文字。"""
    doc = json.loads(_sv_doc(tv.SERVED_VALUES_SCHEMA))
    doc["tenants"] = {tenant: {**doc["tenants"]["t"], **change}}
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_tree(tmp_path, binary=_old_da_guard(tmp_path, json.dumps(doc)))
    assert ei.value.broken and _CANARY not in str(ei.value), str(ei.value)


def test_pythons_own_value_error_is_reported_by_its_type_only(tmp_path, monkeypatch):
    """#3961: an error Python itself raises inside a reading (`float()` here:
    its ValueError quotes the text it refused) reaches the message as its type
    name only (`_lib_validation.error_text`); only this module's own
    `ShapeError` says its sentence."""
    monkeypatch.setattr(tv, "_threshold", float)
    doc = json.loads(_sv_doc(tv.SERVED_VALUES_SCHEMA))
    doc["tenants"]["t"].update({"severities": {"k": "warning"}, "values": {"k": _CANARY}})
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_tree(tmp_path, binary=_old_da_guard(tmp_path, json.dumps(doc)))
    assert ei.value.broken and "(ValueError)" in str(ei.value), str(ei.value)
    assert _CANARY not in str(ei.value), str(ei.value)


@pytest.mark.parametrize("keys", [
    '[]',
    '{"k": {}}',
    '{"k": {"exporter": "yes"}}',
    '{"k": {"exporter": true, "reason": "no_row"}}',
    '{"k": {"exporter": false}}',
    '{"k": {"exporter": false, "reason": "typo"}}',
    '{"k": {"exporter": false, "reason": "no_row", "registered": "no"}}',
    '{"k": {"exporter": false, "reason": "disabled", "disable": "maybe"}}',
    '{"k": {"exporter": false, "reason": "base_disabled", "switched_off_with": 1}}',
    '{"k": {"exporter": true, "refused": "nan"}}',
    '{"k": {"exporter": false, "reason": "value_non_finite"}}',
    '{"k": {"exporter": false, "reason": "no_row", "refused": "non_finite"}}',
    '{"k": {"exporter": false, "reason": "root_default_refused"}}',
], ids=["list", "no-exporter", "exporter-not-bool", "read-with-reason", "unread-without-reason",
        "unknown-reason", "registered-not-bool", "unknown-disable", "switched-off-with-not-str",
        "unknown-refusal", "refused-reason-without-refusal", "refusal-without-refused-reason",
        "root-reason-without-refusal"])
def test_keys_not_of_their_shape_are_refused(tmp_path, keys):
    doc = _sv_doc(tv.SERVED_VALUES_SCHEMA).replace('"keys": {}', f'"keys": {keys}')
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_tree(tmp_path, binary=_old_da_guard(tmp_path, doc))
    assert "keys" in str(ei.value) and ei.value.binary_fault and not ei.value.stale


def test_real_da_guard_names_a_refused_value_apart_from_a_disable(tmp_path, da_guard):
    """#3140: `refused` / `value_non_finite` per key and a no-row segment's
    `reason` are read as da-guard writes them (the facts PR-side readers use
    instead of re-reading the value)."""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\noptional_overrides:\n  - oracle_pga_usage_percent\n",
        "t.yaml": "tenants:\n  t:\n    mysql_connection_usage_percent: \"NaN\"\n    oracle_pga_usage_percent: \"-Inf\"\n"
                  "    mysql_connection_usage_percent_critical:\n      default: \"95\"\n      overrides:\n"
                  "        - window: \"01:00-02:00\"\n          value: \"Inf\"\n"
                  "        - window: \"03:00-04:00\"\n          value: disable\n",
    })
    got = tv.load_served_values(conf_d, at="2026-07-01T12:00:00Z", binary=da_guard, schedules=True)["t"]
    assert got.keys["mysql_connection_usage_percent"] == tv.ServedKey(True, refused="non_finite")
    assert got.keys["oracle_pga_usage_percent"] == tv.ServedKey(False, "value_non_finite", refused="non_finite")
    reasons = [(s.start, s.reason) for s in got.schedules["mysql_connection_usage_percent_critical"].segments
               if s.value is None]
    assert reasons == [("01:00", "value_non_finite"), ("03:00", "disabled")]


def test_real_da_guard_names_a_root_refused_default_the_tenant_does_not_write(tmp_path, da_guard):
    """#3140, #3250: a root `defaults:` value the resolver refuses leaves a
    tenant that does not write the key no row; `keys[]` names it
    (`root_default_refused`, `refused` why) instead of leaving the key out,
    so a reader does not take the lost row for a removal, and the tree names
    it once with the text written (`root_defaults_refused`). (#3832: keys
    the platform does not arm — a refused built-in key falls to the
    built-in value and is served.)"""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n  redis_memory: NaN\n  redis_connected_clients: abc\n",
        "t.yaml": "tenants:\n  t:\n    mysql_connection_usage_percent: \"70\"\n",
    })
    tree = tv.load_served_tree(conf_d, binary=da_guard)
    got = tree.tenants["t"]
    assert got.keys["redis_memory"] == tv.ServedKey(False, "root_default_refused", refused="non_finite")
    assert got.keys["redis_connected_clients"] == tv.ServedKey(False, "root_default_refused", refused="unparsed")
    assert "redis_memory" not in got.values and "redis_memory" not in (got.unserved or {})
    assert tree.root_defaults_refused == (tv.RootDefaultRefused("redis_connected_clients", "abc", "unparsed"),
                                          tv.RootDefaultRefused("redis_memory", "NaN", "non_finite"))


def test_output_without_root_defaults_refused_is_broken(tmp_path):
    doc = _sv_doc(tv.SERVED_VALUES_SCHEMA).replace('"root_defaults_refused": [], ', '', 1)
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_tree(tmp_path, binary=_old_da_guard(tmp_path, doc))
    assert "root_defaults_refused" in str(ei.value) and ei.value.broken and not ei.value.stale


@pytest.mark.parametrize("entries", ['[{"key": "k", "text": "x"}]', '[{"key": "k", "text": "x", "refused": "typo"}]',
                                     '{"k": 1}'])
def test_root_defaults_refused_not_of_its_shape_is_refused(tmp_path, entries):
    doc = _sv_doc(tv.SERVED_VALUES_SCHEMA).replace('"root_defaults_refused": []', '"root_defaults_refused": ' + entries, 1)
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_tree(tmp_path, binary=_old_da_guard(tmp_path, doc))
    assert "root_defaults_refused" in str(ei.value) and ei.value.binary_fault


@pytest.mark.parametrize("reason", ["typo", None])
def test_a_segment_reason_not_of_its_shape_is_refused(reason):
    seg = {"from": "00:00", "to": "24:00", "value": 5, "severity": "warning", "series": [
        {"name": "user_threshold", "labels": {}, "metric_key": "k", "legacy_twin": False,
         "dimensions": {}, "dimensions_regex": {}}], "reason": "disabled"}
    if reason is not None:
        seg = {"from": "00:00", "to": "24:00", "value": None, "reason": reason}
    with pytest.raises(ValueError):
        tv._key_schedule({"segments": [seg]})


def test_routing_not_a_mapping_is_refused(tmp_path):
    doc = _sv_doc(tv.SERVED_VALUES_SCHEMA, ', "state_filters": {}, "routing": "x"')
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_tree(tmp_path, binary=_old_da_guard(tmp_path, doc))
    assert "routing" in str(ei.value) and ei.value.binary_fault


def test_real_da_guard_reports_keys_and_routing(tmp_path, da_guard):
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n",
        "t.yaml": "tenants:\n  t:\n    mysql_conections: 70\n    mysql_connection_usage_percent: 60\n"
                  "    _routing: {receiver: {type: webhook, url: 'https://h.example/t'}}\n",
    })
    got = tv.load_served_values(conf_d, binary=da_guard)["t"]
    assert got.keys["mysql_connection_usage_percent"] == tv.ServedKey(True)
    assert got.keys["mysql_conections"] == tv.ServedKey(False, "no_row")
    assert got.keys["_routing"] == tv.ServedKey(False, "not_exporter_key", True,
                                                {"generator": ("tenant", "platform_tenants")})
    assert "_routing" not in got.values
    assert got.routing["receiver"] == {"type": "webhook", "url": "https://h.example/t"}


def test_disable_effects_are_asked_for_and_read(tmp_path, da_guard):
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n  redis_memory: 70\n",
        "t.yaml": "tenants:\n  t:\n    mysql_conections: disable\n    mysql_connection_usage_percent: disable\n"
                  "    redis_memory: disable\n    redis_memory_critical: 90\n",
    })
    got = tv.load_served_values(conf_d, binary=da_guard, disable_effects=True)["t"].keys
    assert got["mysql_conections"].disable == "noop"
    assert got["mysql_connection_usage_percent"].disable == "effective"
    assert got["redis_memory"].disable == "effective"
    # #3046：critical 跟著 base 關掉，exporter 讀了它（base_disabled）。
    assert got["redis_memory_critical"] == tv.ServedKey(False, "base_disabled",
                                                        switched_off_with="redis_memory")
    # 對照：沒要求就不算（也不付重算的成本）
    plain = tv.load_served_values(conf_d, binary=da_guard)["t"].keys
    assert plain["mysql_conections"].disable is None


def test_custom_alerts_are_read_entry_by_entry(tmp_path, da_guard):
    """#3042：served-values 的 `custom_alerts` 依宣告順序讀成 CustomAlertEntry；
    整段解不開的租戶沒有條目，`custom_alerts_error` 說明原因。"""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n",
        "a.yaml": "tenants:\n  ta:\n    _custom_alerts:\n"
                  "      - {recipe: threshold, name: a, metric: m1, op: '>', window: 5m, threshold: '80:critical'}\n"
                  "      - {recipe: threshold, name: b, metric: m2, op: '>', window: 5m, threshold: disable}\n",
        "b.yaml": "tenants:\n  tb:\n    _custom_alerts: 'not: [a list'\n",
    })
    tree = tv.load_served_tree(conf_d, binary=da_guard)
    ta = tree.tenants["ta"].custom_alerts
    assert [(e.index, e.status, e.severities) for e in ta] == [(0, "served", ("critical",)),
                                                              (1, "disabled", ("warning",))]
    assert ta[0].recipe_id == "threshold__m1__gt__w5m__for1m" and ta[0].spec["name"] == "a"
    assert tree.tenants["tb"].custom_alerts == () and tree.tenants["tb"].custom_alerts_error


def test_a_custom_alert_refused_for_its_threshold_carries_gos_class(tmp_path, da_guard):
    """#3209：exporter 因 `threshold:` 拒收的條目帶 Go 寫的 `refused`（non_finite／unparsed）；
    因其他欄位拒收的、停用的、送出的都沒有。"""
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n",
        "a.yaml": "tenants:\n  ta:\n    _custom_alerts:\n"
                  "      - {recipe: threshold, name: a, metric: m1, op: '>', window: 5m, threshold: 'NaN'}\n"
                  "      - {recipe: threshold, name: b, metric: m2, op: '>', window: 5m, threshold: abc}\n"
                  "      - {recipe: threshold, name: c, metric: m3, op: '>', window: 5x, threshold: '80'}\n"
                  "      - {recipe: threshold, name: d, metric: m4, op: '>', window: 5m, threshold: disable}\n"
                  "      - {recipe: threshold, name: e, metric: m5, op: '>', window: 5m, threshold: '80'}\n",
    })
    ta = tv.load_served_tree(conf_d, binary=da_guard).tenants["ta"].custom_alerts
    assert [(e.status, e.refused) for e in ta] == [
        ("rejected", "non_finite"), ("rejected", "unparsed"), ("rejected", None),
        ("disabled", None), ("served", None)]
    # #3234、#3235：Go 的判定逐筆帶著——門檻值拒收是 value_not_served、其他欄位拒收是
    # custom_alert_rejected；停用與送出的沒有。
    assert [e.finding for e in ta] == ["value_not_served", "value_not_served", "custom_alert_rejected",
                                       None, None]


def _custom_alerts_doc(entry: str) -> str:
    return ('{"schema": "' + tv.SERVED_VALUES_SCHEMA + '", "config_hash": null, "at": "x", "parse_failed": [], "skipped": [], '
            '"unreadable": [], "aliases": {}, "root_defaults_refused": [], "tenants": {"t": {"values": {}, "severities": {}, '
            '"series": {}, "unserved": {}, "dropped": {}, "state_filters": {}, "time_boxes": {}, '
            f'"keys": {{}}, "key_checks": [], "custom_alert_rows": 0, "custom_alerts": [{entry}], '
            '"custom_alerts_finding": null}}}')


@pytest.mark.parametrize("entry, why", [
    ('{"index": 0, "spec": {}, "status": "bogus", "finding": null}', "status"),
    ('{"index": 0, "spec": {}, "status": "served", "finding": null}', "recipe_id"),
    ('{"index": 0, "spec": {}, "status": "rejected", "refused": "bogus", "finding": "value_not_served"}', "refused"),
    ('{"index": 0, "spec": {}, "status": "disabled", "recipe_id": "r", "severities": ["warning"], '
     '"refused": "unparsed", "finding": null}', "refused"),
    ('{"index": 0, "spec": {}, "status": "served", "recipe_id": "r", "severities": ["warning"], '
     '"finding": "custom_alert_rejected"}', "finding"),
    ('{"index": 0, "spec": {}, "status": "rejected", "finding": 1}', "finding"),
], ids=["unknown-status", "served-without-recipe-id", "unknown-refused", "refused-not-rejected",
        "finding-on-served", "finding-not-a-string"])
def test_a_custom_alert_entry_not_of_its_shape_is_refused(tmp_path, entry, why):
    fake = _old_da_guard(tmp_path, _custom_alerts_doc(entry))
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_tree(tmp_path, binary=fake)
    assert "custom alerts that are not of their shape" in str(ei.value) and why in str(ei.value)
    assert not ei.value.stale


def test_custom_alerts_without_a_finding_are_broken(tmp_path):
    """#3234、#3235：沒有 `finding` 的條目不靜默讀成「沒有 finding」（那會讓 validate-config
    對不送的告警 PASS）；這支工具讀的 schema 缺它是壞掉的輸出。"""
    fake = _old_da_guard(tmp_path, _custom_alerts_doc('{"index": 0, "spec": {}, "status": "rejected"}'))
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_tree(tmp_path, binary=fake)
    assert "finding" in str(ei.value) and ei.value.broken and not ei.value.stale


def test_a_tenant_without_custom_alerts_finding_is_broken(tmp_path):
    """#3235：tenant 有 `custom_alerts` 卻沒有 `custom_alerts_finding`：壞掉的輸出。"""
    doc = _custom_alerts_doc('{"index": 0, "spec": {}, "status": "rejected", "finding": "custom_alert_rejected"}')
    doc = doc.replace(', "custom_alerts_finding": null', '')
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_tree(tmp_path, binary=_old_da_guard(tmp_path, doc))
    assert "finding" in str(ei.value) and ei.value.broken and not ei.value.stale


@pytest.mark.parametrize("extra", ['"custom_alerts_finding": 1', '"custom_alerts_finding": "custom_alert_rejected"'],
                         ids=["not-a-string", "without-an-error"])
def test_custom_alerts_finding_not_of_its_shape_is_refused(tmp_path, extra):
    doc = _custom_alerts_doc('{"index": 0, "spec": {}, "status": "rejected", "finding": "custom_alert_rejected"}')
    doc = doc.replace('"custom_alerts_finding": null', extra)
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_tree(tmp_path, binary=_old_da_guard(tmp_path, doc))
    assert "custom_alerts_finding" in str(ei.value) and not ei.value.stale


def test_partial_reads_the_rest_of_a_tree_with_a_file_that_does_not_decode(tmp_path, da_guard):
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n",
        "a.yaml": "tenants:\n  ta:\n    mysql_connection_usage_percent: 70\n",
        "bad.yaml": "tenants:\n  tb: [unclosed\n",
    })
    with pytest.raises(tv.ParseFailedError):
        tv.load_served_tree(conf_d, binary=da_guard)
    tree = tv.load_served_tree(conf_d, binary=da_guard, partial=True)
    assert "ta" in tree.tenants and tree.parse_failed == ["bad.yaml"]


# ── --tenant 子集模式（ADR-205 §5）──────────────────────────────────────────

def test_the_subset_readers_return_the_requested_tenants_and_the_absent(tmp_path, da_guard):
    conf_d = _tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n",
        "a.yaml": "tenants:\n  t-a:\n    mysql_connection_usage_percent: 50\n",
        "b.yaml": "tenants:\n  t-b:\n    mysql_connection_usage_percent: 60\n",
    })
    served = tv.load_served_tree(conf_d, binary=da_guard, tenants=iter(["t-b", "t-gone", "t-b"]))
    assert sorted(served.tenants) == ["t-b"] and served.absent == ("t-gone",)
    effective = tv.load_effective_tree(conf_d, binary=da_guard, tenants=["t-b", "t-gone"])
    assert sorted(effective.tenants) == ["t-b"] and effective.absent == ("t-gone",)
    whole = tv.load_served_tree(conf_d, binary=da_guard)
    assert sorted(whole.tenants) == ["t-a", "t-b"] and whole.absent == ()
    assert whole.tenants["t-b"].values == served.tenants["t-b"].values
    with pytest.raises(ValueError):
        tv.load_served_tree(conf_d, binary=da_guard, tenants=[])


@pytest.mark.parametrize("change", [
    {"tenants_requested": ["t-x"]},                             # not what was asked
    {"tenants_absent": ["t-a"]},                                # computed and absent at once
    {"tenants_absent": []},                                     # t-b neither computed nor absent
])
def test_a_subset_document_that_does_not_answer_the_request_is_refused(tmp_path, change):
    """A requested tenant missing from both `tenants` and `tenants_absent`
    would read as one the exporter does not serve: the document is not
    da-guard's (`broken`), never a reading."""
    require_shebang_scripts()  # the stand-in da-guard below is a `#!` script
    doc = json.loads(_sv_doc(tv.SERVED_VALUES_SCHEMA).replace('"t": {', '"t-a": {'))
    doc.update({"tenants_requested": ["t-a", "t-b"], "tenants_absent": ["t-b"]}, **change)
    out = tmp_path / "doc.json"
    out.write_text(json.dumps(doc), encoding="utf-8")
    fake = tmp_path / "fake-da-guard"
    fake.write_text(f"#!/bin/sh\ncat '{out}'\n", encoding="utf-8")
    fake.chmod(0o755)
    with pytest.raises(tv.ServedValuesError) as ei:
        tv.load_served_tree(tmp_path, binary=str(fake), tenants=["t-a", "t-b"])
    assert ei.value.broken, ei.value


@pytest.mark.parametrize("tenants, error", [
    ("t-a", TypeError),          # a bare string: its characters are not the tenants
    (b"t-a", TypeError),
    ([1], TypeError),            # not str(1): a tenant id is a string
    ([None], TypeError),
    (["t-\udcff"], ValueError),  # not UTF-8: JSON cannot carry it back
    ([], ValueError),            # no tenant is not the whole tree
    (["t-a", ""], ValueError),
])
def test_a_request_that_is_not_tenant_ids_is_the_callers_mistake(tenants, error):
    with pytest.raises(error):
        tv.requested_tenants(tenants)


def test_a_request_is_sorted_and_deduplicated():
    assert tv.requested_tenants(iter(["t-b", "t-a", "t-b"])) == ["t-a", "t-b"]
    assert tv.requested_tenants(None) is None


def test_key_checks_of_the_wrong_shape_are_refused_not_read_as_none():
    """served-values' key_checks is the exporter's word: a document of the
    wrong shape (a field missing or extra, a kind outside the closed set, a
    replacement on a `version` label kind) is a broken da-guard, never "no
    check". The sentences a da-guard older than #3703 wrote are named older
    by the document's schema, not here: under this reader's schema they are
    broken output too."""
    rec = {"kind": "renamed", "key": "mysql_cpu", "head": "mysql_cpu",
           "replacement_head": "mysql_threads_running", "reason": "r"}
    assert tv._key_checks([rec]) == (tv.KeyCheck("renamed", "mysql_cpu", "mysql_cpu",
                                                 "mysql_threads_running", "r"),)
    assert tv._key_checks([]) == ()
    for bad in ({"version_labels": []}, ["a"], [dict(rec, kind="typo")], [dict(rec, replacement_head=None)],
                [dict(rec, kind="version_label_empty")], [dict(rec, extra=1)], [dict(rec, key=1)],
                [{k: v for k, v in rec.items() if k != "reason"}], "a"):
        with pytest.raises((TypeError, ValueError)):
            tv._key_checks(bad)
    with pytest.raises(TypeError):
        tv._key_checks({"version_labels": ["a"], "renames": []})


def test_served_schedules_of_a_tree_no_file_of_which_reads_name_the_files(tmp_path, da_guard):
    """#3991：每個設定檔都讀不到時 da-guard 什麼都沒讀（exit 3），文件仍帶 `ungathered: []`；
    讀取端照 `unreadable` 點名那些檔，不把文件當成壞掉的輸出。"""
    conf_d = tmp_path / "conf.d"
    conf_d.mkdir()
    symlink_or_skip(tmp_path / "nowhere.yaml", conf_d / "a.yaml")  # a dangling link: unreadable
    day = tv.load_served_schedules(conf_d, at="2026-07-01T12:00:00Z", binary=da_guard, partial=True)
    assert day.tenants == {} and day.ungathered == ()
    assert [(u.file, u.reason) for u in day.unreadable] == [("a.yaml", "stat_error")]


# ── #4027: the whole day as a tool hands it on ──────────────────────────────

def test_key_schedule_as_json_mirrors_da_guards_segments():
    import _lib_tenant_values as tv
    day = tv.KeySchedule(segments=[
        tv.ScheduleSegment("00:00", "10:00", 5.0, "warning", series=()),
        tv.ScheduleSegment("10:00", "12:00", None, None, reason="disabled"),
        tv.ScheduleSegment("12:00", "13:00", None, None),
        tv.ScheduleSegment("13:00", "24:00", None, None, error="cannot be gathered"),
    ], expires=None, expired=None)
    assert day.as_json() == [
        {"from": "00:00", "to": "10:00", "value": 5.0, "severity": "warning"},
        {"from": "10:00", "to": "12:00", "value": None, "reason": "disabled"},
        {"from": "12:00", "to": "13:00", "value": None},
        {"from": "13:00", "to": "24:00", "error": "cannot be gathered"},
    ]


def test_key_schedule_as_json_is_da_guards_segments_without_series(tmp_path):
    # #4027 review: a hand-written expectation cannot see a field Go adds.
    # Differential: da-guard's own segments, `series` left out, are what
    # `as_json` gives — a field Go adds turns this red until it is carried.
    import json as _json
    import os as _os
    import subprocess as _sp
    import _lib_tenant_values as tv
    (tmp_path / "_defaults.yaml").write_text(
        "defaults:\n  custom_q: 80\n  custom_r: 5\n", encoding="utf-8")
    (tmp_path / "ta.yaml").write_text(
        "tenants:\n  ta:\n    custom_q:\n      default: \"60\"\n      overrides:\n"
        "        - window: \"01:00-02:00\"\n          value: disable\n"
        "        - window: \"03:00-04:00\"\n          value: \"70:critical\"\n"
        "        - window: \"05:00-06:00\"\n          value: abc\n"
        "    custom_r:\n      default: disable\n      expires: \"2099-01-01T00:00:00Z\"\n",
        encoding="utf-8")
    at = "2026-11-13T12:00:00Z"
    raw = _json.loads(_sp.run(
        [_os.environ["DA_GUARD_BINARY"], "served-values", "--config-dir", str(tmp_path),
         "--schedules-only", "--at", at], capture_output=True, text=True, encoding="utf-8",
        check=True, timeout=120).stdout)["tenants"]["ta"]["schedules"]
    got = tv.load_served_schedules(tmp_path, at=at).tenants["ta"]
    assert set(got) == set(raw)
    for key, day in got.items():
        want = [{k: v for k, v in seg.items() if k != "series"} for seg in raw[key]["segments"]]
        assert day.as_json() == want, key
    assert {"reason"} <= {k for seg in raw["custom_q"]["segments"] for k in seg}


def test_ungathered_refusal_names_every_part():
    import _lib_tenant_values as tv
    assert tv.ungathered_refusal(()) is None
    text = tv.ungathered_refusal((tv.UngatheredPart("01:00", "01:29", "HTTP 500"),
                                  tv.UngatheredPart("22:00", "24:00", "dup")))
    assert "01:00-01:29 UTC (HTTP 500)" in text and "22:00-24:00 UTC (dup)" in text


@pytest.mark.parametrize("entry, kind", [
    ("mariadb@east", "mariadb"), ("redis", "redis"), ("", ""), ("@east", ""), ("a@b@c", "a")])
def test_expected_exporter_kind_is_the_part_before_at(entry, kind):
    """#4097: an `_expected_exporters` entry is `kind` or `kind@cluster`; a
    consumer that asks by kind takes the part before `@` (the exporter's own
    ExpectedExporterKind, pinned to the same cases in expected_exporters_test.go)."""
    assert tv.expected_exporter_kind(entry) == kind


def test_expected_exporter_kinds_names_each_kind_once_in_order():
    assert tv.expected_exporter_kinds(["mariadb@east", "redis", "mariadb@west"]) == ["mariadb", "redis"]
    assert tv.expected_exporter_kinds(()) == []


def test_served_facts_carry_per_cluster_entries_as_written(tmp_path, da_guard):
    """What da-guard serves for `_expected_exporters` is the entries as
    written — a list of strings, the shape it always had."""
    root = _tree(tmp_path, {
        "_defaults.yaml": "defaults:\n  mysql_connections: 80\n",
        "t1.yaml": "tenants:\n  t1:\n    _expected_exporters: [mariadb@east, mariadb@west, redis]\n",
        "t2.yaml": "tenants:\n  t2:\n    _expected_exporters: [redis, redis@east]\n"})
    facts = tv.load_served_facts(root, binary=da_guard)
    assert facts.tenants["t1"].expected_exporters == ("mariadb@east", "mariadb@west", "redis")
    assert facts.tenants["t2"].expected_exporters == ()


def test_served_key_reasons_match_da_guards_closed_set():
    """`SERVED_KEY_REASONS` is the reader's copy of da-guard's
    `keyReason*` constants (cmd/da-guard, served-values `keys[*].reason`):
    a reason da-guard gives that the set lacks makes every served-values
    read of that tree refuse the document. Read off every non-test Go file
    of the package, so a constant declared in another file counts too;
    an empty read fails rather than passing on nothing (#4570)."""
    import re
    pkg = Path(__file__).resolve().parents[2] / "components/threshold-exporter/app/cmd/da-guard"
    go = set()
    for f in sorted(pkg.glob("*.go")):
        if f.name.endswith("_test.go"):
            continue
        go |= set(re.findall(r'^\s*keyReason\w+\s*=\s*"([a-z_]+)"', f.read_text(encoding="utf-8"), re.M))
    assert "no_row" in go, f"read no keyReason constant under {pkg}"
    assert go == set(tv.SERVED_KEY_REASONS), (sorted(go - tv.SERVED_KEY_REASONS), sorted(tv.SERVED_KEY_REASONS - go))
