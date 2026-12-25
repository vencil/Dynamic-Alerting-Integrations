"""`da-tools explain-keys`（ADR-205 §9）：逐鍵列出來源、讀取端、判決與 disable 的作用，
並以 `--assert` 對照預期結果。以行程方式跑，與 pipeline 一樣讀結束碼。"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

import explain_keys as ek

pytestmark = pytest.mark.usefixtures("da_guard_env")

_DEFAULTS = "defaults:\n  mysql_connection_usage_percent: 80\n  mysql_slave_lag: 30\n  redis_memory: 70\n"
_TENANT = ("tenants:\n  db-a:\n    mysql_conections: \"70\"\n    mysql_slave_lagg: disable\n"
           "    redis_memory: disable\n    redis_memory_critical: \"90\"\n    _namespaces: [prod-ns]\n")


def _run(*args):
    return subprocess.run([sys.executable, "-X", "utf8", ek.__file__, *map(str, args)],
                          capture_output=True, encoding="utf-8", errors="replace", timeout=300)


@pytest.fixture
def conf_d(tmp_path):
    d = tmp_path / "conf.d"
    d.mkdir()
    (d / "_defaults.yaml").write_text(_DEFAULTS, encoding="utf-8")
    (d / "db-a.yaml").write_text(_TENANT, encoding="utf-8")
    (d / "db-b.yaml").write_text("tenants:\n  db-b:\n    mysql_connection_usage_percent: 60\n", encoding="utf-8")
    return d


def _run_env(env_binary, *args):
    """`_run` with `$DA_GUARD_BINARY` set to *env_binary* (unset for None)
    and no da-guard on `$PATH`."""
    import os
    env = {k: v for k, v in os.environ.items() if k != "DA_GUARD_BINARY"}
    env["PATH"] = os.pathsep.join(p for p in env.get("PATH", "").split(os.pathsep)
                                  if not (Path(p) / "da-guard").exists())
    if env_binary is not None:
        env["DA_GUARD_BINARY"] = env_binary
    return subprocess.run([sys.executable, "-X", "utf8", ek.__file__, *map(str, args)],
                          capture_output=True, encoding="utf-8", errors="replace",
                          timeout=300, env=env)


@pytest.mark.parametrize("env", ["none", "decoy"])
def test_the_flag_binary_reads_and_lists(conf_d, tmp_path, da_guard_binary, env):
    """#3206 round 2 (M2): `--da-guard-binary` / `--timeout` are THE da-guard
    of the run — the conf.d listing `_lib_confd` takes on its behalf (the
    root `_policies` note, the root platform files) as well as the tree and
    served-values reads. Flag only: rc 0. Flag plus a `$DA_GUARD_BINARY`
    that records and fails: no stage runs it."""
    from _platform_fs import require_shebang_scripts
    require_shebang_scripts()
    log = tmp_path / "decoy-calls"
    decoy = tmp_path / "decoy-da-guard"
    decoy.write_text(f"#!/bin/sh\necho \"$*\" >> '{log}'\nexit 9\n", encoding="utf-8")
    decoy.chmod(0o755)
    p = _run_env(str(decoy) if env == "decoy" else None, "--config-dir", conf_d,
                 "--tenant", "db-a", "--da-guard-binary", da_guard_binary, "--timeout", "120")
    assert p.returncode == 0, p.stderr
    assert not log.exists(), log.read_text(encoding="utf-8")


def _json(p):
    doc = json.loads(p.stdout)
    assert doc["schema"] == ek.SCHEMA
    return doc


def test_the_table_lists_every_key_with_its_verdict(conf_d):
    p = _run("--config-dir", conf_d, "--tenant", "db-a")
    assert p.returncode == 0, p.stderr
    lines = p.stdout.splitlines()
    assert lines[0] == "db-a"
    row = {ln.split()[0]: ln.split() for ln in lines[2:] if ln.startswith("  ") and len(ln.split()) == 6}
    assert row["mysql_conections"][1:] == ["db-a.yaml", "—", "unread", "error", "—"]
    assert row["mysql_slave_lagg"][3:] == ["unread", "warning", "noop"]
    assert row["redis_memory"][2:] == ["exporter", "read", "—", "effective"]
    # 退役保留鍵（#4892）：沒有讀取端，判 unread error。
    assert row["_namespaces"][2:5] == ["—", "unread", "error"]
    assert "db-b" not in p.stdout  # --tenant 只列那個租戶
    # 那條 critical 跟著 base 關掉（#3046）：exporter 讀了，判 read。
    assert row["redis_memory_critical"][2:4] == ["exporter", "read"]


def test_an_inherited_sibling_switched_off_with_its_base(tmp_path):
    """#3046: the inherited critical tier is switched off with its base: read,
    not served, no finding."""
    d = tmp_path / "conf.d"
    (d / "team").mkdir(parents=True)
    (d / "_defaults.yaml").write_text(_DEFAULTS, encoding="utf-8")
    (d / "team" / "_defaults.yaml").write_text("defaults:\n  redis_memory_critical: 95\n", encoding="utf-8")
    (d / "team" / "db-a.yaml").write_text("tenants:\n  db-a:\n    redis_memory: disable\n", encoding="utf-8")
    doc = _json(_run("--config-dir", d, "--json"))
    e = {x["key"]: x for x in doc["tenants"]["db-a"]}["redis_memory_critical"]
    assert (e["verdict"], e["read_by"], e["file"]) == \
        ("read", ["exporter"], "team/_defaults.yaml")
    assert doc["findings"] == []


def test_two_keys_of_one_series_are_named_together(tmp_path):
    """#5198: the finding's line names the other key of the series."""
    (tmp_path / "_defaults.yaml").write_text(_DEFAULTS, encoding="utf-8")
    (tmp_path / "db-a.yaml").write_text(
        'tenants:\n  db-a:\n    redis_memory: "90:critical"\n    redis_memory_critical: 95\n', encoding="utf-8")
    p = _run("--config-dir", tmp_path)
    assert ("error: series_collision: redis_memory in db-a.yaml "
            "(one /metrics series with redis_memory_critical) — db-a") in p.stdout, p.stdout


def test_json_carries_the_value_and_nothing_read_at_one_instant(conf_d):
    """#3835: each key is judged over the whole day; no row carries what
    /metrics served at --at (v1's `served`). v3 (#3832): no `undecidable`."""
    doc = _json(_run("--config-dir", conf_d, "--json"))
    assert doc["schema"] == "da-tools.explain-keys/v3"
    assert doc["status"] == "ok" and set(doc["tenants"]) == {"db-a", "db-b"}
    e = {x["key"]: x for x in doc["tenants"]["db-b"]}["mysql_connection_usage_percent"]
    assert (e["value"], e["layer"], e["file"]) == (60, "tenant", "db-b.yaml")
    assert all("served" not in x for rows in doc["tenants"].values() for x in rows)
    assert doc["assert_differences"] == []


def test_an_assert_file_pinning_served_is_refused_by_name(conf_d, tmp_path):
    """#3835: a v1 expected file that pins `served` (what /metrics served at
    one instant) is refused, naming why the field is gone — never compared
    as if it passed, never read as a misspelling."""
    golden = tmp_path / "v1.json"
    golden.write_text(json.dumps({"tenants": {"db-b": [
        {"key": "mysql_connection_usage_percent", "verdict": "read", "served": 60.0}]}}), encoding="utf-8")
    p = _run("--config-dir", conf_d, "--assert", golden, "--json")
    assert p.returncode == 2 and p.stdout == "", p.stderr
    assert "field `served` removed in schema v2" in p.stderr and "served-values --at" in p.stderr, p.stderr


def test_an_assert_file_carrying_undecidable_is_refused_by_name(conf_d, tmp_path):
    """#3832: a v2 expected file (this tool's older output) carries the
    top-level `undecidable`; it is refused naming why the field is gone,
    not as an unknown field."""
    golden = tmp_path / "v2.json"
    golden.write_text(json.dumps({"schema": "da-tools.explain-keys/v2", "undecidable": False,
                                  "tenants": {"db-b": [{"key": "mysql_connection_usage_percent"}]}}),
                      encoding="utf-8")
    p = _run("--config-dir", conf_d, "--assert", golden, "--json")
    assert p.returncode == 2 and p.stdout == "", p.stderr
    assert "field `undecidable` removed in schema v3" in p.stderr, p.stderr
    assert "unknown top-level" not in p.stderr, p.stderr


def test_assert_passes_on_its_own_output_and_fails_on_a_difference(conf_d, tmp_path):
    golden = tmp_path / "golden.json"
    golden.write_text(_run("--config-dir", conf_d, "--json").stdout, encoding="utf-8")
    assert _run("--config-dir", conf_d, "--assert", golden).returncode == 0

    doc = json.loads(golden.read_text(encoding="utf-8"))
    for e in doc["tenants"]["db-a"]:
        if e["key"] == "mysql_conections":
            e["verdict"] = "read"
    golden.write_text(json.dumps(doc), encoding="utf-8")
    p = _run("--config-dir", conf_d, "--assert", golden)
    assert p.returncode == 1
    assert 'ASSERT: db-a: mysql_conections: verdict: expected "read", got "unread"' in p.stderr


def test_assert_compares_only_the_fields_given_but_every_key(conf_d, tmp_path):
    """預期檔可以只寫判決；但租戶的鍵要列全，多一個少一個都算不同。"""
    got = _json(_run("--config-dir", conf_d, "--json", "--tenant", "db-a"))
    slim = {"tenants": {"db-a": [{"key": e["key"], "verdict": e["verdict"]} for e in got["tenants"]["db-a"]]}}
    golden = tmp_path / "slim.json"
    golden.write_text(json.dumps(slim), encoding="utf-8")
    assert _run("--config-dir", conf_d, "--assert", golden).returncode == 0

    slim["tenants"]["db-a"] = [e for e in slim["tenants"]["db-a"] if e["key"] != "_namespaces"]
    golden.write_text(json.dumps(slim), encoding="utf-8")
    p = _run("--config-dir", conf_d, "--assert", golden, "--json")
    assert p.returncode == 1
    assert _json(p)["assert_differences"] == ["db-a: _namespaces: in the result, not expected"]


@pytest.mark.parametrize("entries, reason", [
    ([{"key": "mysql_connection_usage_percent", "verdcit": "read"}], "unknown field"),
    ([{"key": "mysql_connection_usage_percent", "verdict": "unread"}, {"key": "mysql_connection_usage_percent", "verdict": "read"}],
     "listed twice"),
    ("top-level", "unknown top-level"),
])
def test_an_assert_file_that_would_pass_vacuously_is_refused(conf_d, tmp_path, entries, reason):
    golden = tmp_path / "bad.json"
    doc = {"tenants": {"db-b": entries}}
    if entries == "top-level":
        doc = {"tenat": {"db-b": [{"key": "mysql_connection_usage_percent", "verdict": "unread"}]}, "tenants": {}}
    golden.write_text(json.dumps(doc), encoding="utf-8")
    p = _run("--config-dir", conf_d, "--assert", golden, "--json")
    # #3617: a caller error prints no document; the reason is on stderr.
    assert p.returncode == 2 and p.stdout == "" and reason in p.stderr, p.stderr


@pytest.mark.parametrize("args, reason", [
    (["--tenant", "nope"], "no such tenant"),
    (["--assert", "/nonexistent/golden.json"], "--assert /nonexistent/golden.json: "),
])
def test_caller_errors_exit_2_with_one_json_document(conf_d, args, reason):
    """#3617: a caller error leaves stdout empty, the reason on stderr (it
    used to be one `status: caller_error` document with `tenants` empty)."""
    p = _run("--config-dir", conf_d, "--json", *args)
    assert p.returncode == 2
    assert p.stdout == ""
    assert reason in p.stderr, p.stderr


def test_a_missing_config_dir_is_a_caller_error(tmp_path):
    p = _run("--config-dir", tmp_path / "nope", "--json")
    # #3617: a caller error prints no document; the cause is on stderr.
    assert p.returncode == 2 and p.stdout == ""
    assert "nope: No such file or directory" in p.stderr, p.stderr


def test_a_tree_with_no_root_platform_file_is_judged(tmp_path):
    """#3832：沒讀到任何根平台檔的樹照常判（平台預設啟用的閾值內建在讀取端，
    ADR-205 §7）：拼錯的閾值鍵判 unread（no_row），不再是 undecidable。"""
    d = tmp_path / "conf.d"
    d.mkdir()
    (d / "ta.yaml").write_text("tenants:\n  ta:\n    mysql_conections: 70\n", encoding="utf-8")
    p = _run("--config-dir", d, "--json")
    assert p.returncode == 0, p.stderr
    doc = _json(p)
    assert "undecidable" not in doc  # v3 (#3832): no such field
    row = next(r for r in doc["tenants"]["ta"] if r["key"] == "mysql_conections")
    assert (row["verdict"], row["reason"]) == ("unread", "no_row")


def test_subdirectory_policies_it_does_not_count_are_named(tmp_path):
    """`_policies` 只從根 `_defaults.yaml` 讀（與 Policy-as-Code 相同）；子目錄的不算，
    要說出來，否則使用者看不出某個 key 為何判成沒人讀。"""
    d = tmp_path / "conf.d"
    (d / "sub").mkdir(parents=True)
    (d / "_defaults.yaml").write_text("defaults:\n  mysql_connection_usage_percent: 80\n", encoding="utf-8")
    (d / "sub" / "_defaults.yaml").write_text(
        "_policies:\n  - {name: p1, target: custom_metric, operator: required, severity: error}\n",
        encoding="utf-8")
    (d / "sub" / "ta.yaml").write_text("tenants:\n  ta:\n    custom_metric: 5\n", encoding="utf-8")
    p = _run("--config-dir", d)
    assert p.returncode == 0, p.stderr
    assert "`_policies` are read from the root" in p.stderr and "sub/_defaults.yaml" in p.stderr


def test_a_profile_key_no_tenant_binds_is_a_finding_with_no_tenant(tmp_path):
    """#3042: a `_` key no reader reads in a profile is a finding on the
    profile file even when no tenant binds it — `tenants` is `[]`, the table
    says `no tenant` — and `--tenant` lists only findings reaching it."""
    d = tmp_path / "conf.d"
    d.mkdir()
    (d / "_defaults.yaml").write_text(_DEFAULTS, encoding="utf-8")
    (d / "_profiles.yaml").write_text("profiles:\n  p1:\n    _unknown_thing: bad\n", encoding="utf-8")
    (d / "db-b.yaml").write_text("tenants:\n  db-b:\n    mysql_connection_usage_percent: 60\n", encoding="utf-8")
    p = _run("--config-dir", d, "--json")
    assert p.returncode == 0, p.stderr
    got = [(f["file"], f["key"], f["reason"], f["tenants"]) for f in _json(p)["findings"]]
    assert got == [("_profiles.yaml", "_unknown_thing", "unregistered", [])]
    p = _run("--config-dir", d)
    assert "error: unread: _unknown_thing in _profiles.yaml (unregistered) — no tenant" in p.stdout
    p = _run("--config-dir", d, "--tenant", "db-b", "--json")
    assert _json(p)["findings"] == []



def test_each_row_and_finding_is_da_guards_own(tmp_path, da_guard_binary):
    """#4077：每鍵輸出與 findings 就是 `da-guard key-verdict` 的那一列與那一筆（每鍵去掉
    tenant，本來就不在 da-guard 的 JSON 裡）——直接拿 da-guard 的輸出比，不再由手寫清單
    或文件逐欄宣稱。樹裡放了 dead_entry 的兩種條目（被遮住的 window、被蓋滿的 default：
    Go 不寫空的 `window`）、與非 dead_entry 的 finding（`dead_entries` 是 null）。"""
    d = tmp_path / "conf.d"
    d.mkdir()
    (d / "_defaults.yaml").write_text(_DEFAULTS, encoding="utf-8")
    (d / "a.yaml").write_text(
        "tenants:\n  t1:\n    mysql_conections: 70\n"
        "    mysql_connection_usage_percent:\n      default: \"70\"\n      overrides:\n"
        "        - window: \"22:00-06:00\"\n          value: \"1000\"\n"
        "        - window: \"01:00-03:00\"\n          value: \"5\"\n"
        "    redis_memory:\n      default: \"60\"\n      overrides:\n"
        "        - window: \"00:00-12:00\"\n          value: \"61\"\n"
        "        - window: \"12:00-00:00\"\n          value: \"62\"\n", encoding="utf-8")
    g = subprocess.run([da_guard_binary, "key-verdict", "--config-dir", str(d)],
                       capture_output=True, encoding="utf-8", timeout=300)
    assert g.returncode == 0, g.stderr
    want = json.loads(g.stdout)
    p = _run("--config-dir", d, "--json")
    assert p.returncode == 0, p.stderr
    doc = _json(p)
    assert doc["tenants"] == want["tenants"]
    assert doc["findings"] == want["findings"]
    kinds = {f["kind"] for f in want["findings"]}
    reasons = {e["reason"] for f in want["findings"] for e in f["dead_entries"] or ()}
    assert {"dead_entry", "unread"} <= kinds and {"window_covered", "default_covered"} <= reasons, \
        (kinds, reasons)  # 樹真的涵蓋了上面說的形狀


def test_a_dead_entry_is_written_as_da_guard_writes_it(tmp_path):
    """#4077：排程裡永遠不生效的條目在判決裡仍是 `read`、沒有等級，只看得到
    `dead_entries`（物件，不是位置陣列）；`--assert` 釘得住它。"""
    d = tmp_path / "conf.d"
    d.mkdir()
    (d / "_defaults.yaml").write_text(_DEFAULTS, encoding="utf-8")
    (d / "a.yaml").write_text(
        "tenants:\n  t1:\n    mysql_connection_usage_percent:\n      default: \"70\"\n      overrides:\n"
        "        - window: \"22:00-06:00\"\n          value: \"1000\"\n"
        "        - window: \"01:00-03:00\"\n          value: \"5\"\n", encoding="utf-8")
    p = _run("--config-dir", d, "--json")
    assert p.returncode == 0, p.stderr
    doc = _json(p)
    dead = [{"entry": "overrides[1]", "window": "01:00-03:00", "value": "5", "reason": "window_covered"}]
    row = {x["key"]: x for x in doc["tenants"]["t1"]}["mysql_connection_usage_percent"]
    assert (row["verdict"], row["severity"], row["dead_entries"]) == ("read", None, dead)
    [f] = [f for f in doc["findings"] if f["kind"] == "dead_entry"]
    assert (f["dead_entries"], f["tenants"]) == (dead, ["t1"])
    expected = tmp_path / "expected.json"
    expected.write_text(json.dumps({"tenants": {"t1": [
        {"key": k, **({"dead_entries": dead} if k == "mysql_connection_usage_percent" else {})}
        for k in {x["key"] for x in doc["tenants"]["t1"]}]}}), encoding="utf-8")
    assert _run("--config-dir", d, "--assert", expected).returncode == 0
    expected.write_text(expected.read_text(encoding="utf-8").replace("01:00-03:00", "02:00-03:00"),
                        encoding="utf-8")
    p = _run("--config-dir", d, "--assert", expected)
    assert p.returncode == 1 and "dead_entries: expected" in p.stderr, p.stderr
