"""已知變更的注入測試：改了什麼，config-diff 的報告就要剛好寫什麼（ADR-204 §6）。

在出貨的範例 conf.d 上各做一個已知的改動，拿整份 JSON 報告逐欄比對：鍵、租戶、
前後值都要對，沒有列在期望裡的區段必須是空的。少一行是漏報，多一行是誤報，兩種都紅。

與 `test_config_diff_carriers.py` 的分工：那邊問「平台檔的每個頂層鍵改了，該響的
面向有沒有響」；這裡問「響的內容對不對」，租戶自己的檔也在內。

期望值是依範例樹的內容手寫的，不是從輸出抄的；平台內建預設讀閾值登記檔。`test_every_section_has_an_injection`
要求報告的每個變更區段至少有一個注入；新增區段時會紅。
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]

import config_diff as cd  # noqa: E402

SAMPLE = ROOT / "components" / "threshold-exporter" / "config" / "conf.d"
AT = "2026-10-10T00:00:00Z"
MYSQL_A = '    mysql_connection_usage_percent: "70"\n'

pytestmark = pytest.mark.usefixtures("da_guard_env")


def _sub(rel: str, old: str, new: str):
    def edit(d: Path) -> None:
        p = d / rel
        text = p.read_text(encoding="utf-8")
        assert text.count(old) == 1, f"{old!r} occurs {text.count(old)} times in {rel}: the sample moved"
        p.write_text(text.replace(old, new), encoding="utf-8")
    return edit


def _file(rel: str, text: str):
    return lambda d: (d / rel).write_text(text, encoding="utf-8")


def _threshold(key, old, new, change, tenants, **more):
    return {"threshold_changes": [{"key": key, "old": old, "new": new, "change": change,
                                   "tenants": tenants, **more}]}


def _settings(tenants, *rows):
    return {"setting_changes": [{"key": k, "old": old, "new": new, "change": change, "tenants": tenants}
                                for k, old, new, change in rows]}


def _platform(key, rel="_defaults.yaml", status=cd.SETTING_RENDERED):
    """Compared by file, key and status: the note is prose, the views are
    test_config_diff_carriers.py's."""
    return {"platform_settings": [(rel, key, status)]}


def _node(tenant):
    return [f'tenant="{tenant}"']


def _pair(old, new):
    return {"old": old, "new": new}


def _add_to_db_a(line: str):
    return _sub("db-a.yaml", MYSQL_A, MYSQL_A + line)


HIDDEN = _pair("<redacted>", "<redacted>")
CONNS = "mysql_global_status_threads_connected"


def _conns(threshold):
    return {"metric": CONNS, "threshold": threshold, "mode": "page",
            "recipe_id": f"threshold__{CONNS}__gt__w5m__for1m"}


# (id, edit, exit code, the sections of the report that are not empty)
CASES = [
    # ── thresholds in a tenant's own file ──
    ("threshold-looser", _sub("db-a.yaml", MYSQL_A, MYSQL_A.replace("70", "75")), 1,
     _threshold("mysql_connection_usage_percent", 70, 75, "looser", ["db-a"])),
    ("threshold-tighter",
     _sub("examples/es-prod.yaml", 'es_search_latency_ms: "1000"', 'es_search_latency_ms: "400"'), 1,
     _threshold("es_search_latency_ms", 1000, 400, "tighter", ["es-prod"])),
    # without the override the tenant gets the built-in default, 80
    ("override-removed", _sub("db-a.yaml", MYSQL_A, ""), 1,
     _threshold("mysql_connection_usage_percent", 70, 80, "looser", ["db-a"])),
    ("threshold-disabled", _sub("db-a.yaml", MYSQL_A, MYSQL_A.replace("70", "disable")), 1,
     _threshold("mysql_connection_usage_percent", 70, "disable", "toggled", ["db-a"], disabled=["new"])),
    ("critical-added", _add_to_db_a('    mysql_connection_usage_percent_critical: "90"\n'), 1,
     _threshold("mysql_connection_usage_percent_critical", None, 90, "added", ["db-a"])),
    ("dimension-added", _add_to_db_a('    container_cpu{version="v2"}: "60"\n'), 1,
     _threshold('container_cpu{version="v2"}', None, 60, "added", ["db-a"])),
    ("dimension-disabled-to-no-effect", _add_to_db_a('    container_cpu{version="v9"}: "disable"\n'), 1,
     {**_threshold('container_cpu{version="v9"}', None, "disable", "added", ["db-a"], disabled=["new"]),
      "disable_warnings": [{"key": 'container_cpu{version="v9"}', "disable": "noop", "tenants": ["db-a"]}]}),
    ("unknown-key", _add_to_db_a('    zz_no_such_key: "5"\n'), 1,
     _threshold("zz_no_such_key", None, "5", "added", ["db-a"], not_served=["new"])),
    # ── a platform default: db-b sets its own container_memory ──
    ("platform-default",
     _sub("_defaults.yaml", "\ndimensions:\n", "\ndefaults:\n  container_memory: 60\n\ndimensions:\n"), 1,
     {**_threshold("container_memory", 85, 60, "tighter", ["db-a", "es-prod", "mongo-prod", "redis-prod"]),
      **_platform("defaults")}),
    # ── tenant settings ──
    ("state-filter-on",
     _sub("db-b.yaml", '_state_container_crashloop: "disable"', '_state_container_crashloop: "enable"'), 1,
     _settings(["db-b"], ("_state_container_crashloop", False, True, "modified"),
               ("state_filters.container_crashloop", None, "critical", "added"))),
    ("silent-mode", _sub("db-b.yaml", '_silent_mode: "warning"', '_silent_mode: "critical"'), 1,
     _settings(["db-b"], ("_silent_mode", ["warning"], ["critical"], "modified"))),
    ("metadata", _add_to_db_a('    _metadata:\n      owner: "team-x"\n'), 1,
     _settings(["db-a"], ("_metadata.owner", "", "team-x", "modified"))),
    ("expected-exporters",
     _sub("db-a.yaml", "_expected_exporters: [mariadb]", "_expected_exporters: [mariadb, redis]"), 1,
     _settings(["db-a"], ("_expected_exporters", ["mariadb"], ["mariadb", "redis"], "modified"))),
    ("custom-alert-threshold", _sub("db-b.yaml", 'threshold: "150:warning"', 'threshold: "200:warning"'), 1,
     {"custom_alert_changes": [{
         "name": "mariadb_conns_high", "change": "modified", "old": _conns("150:warning"),
         "new": _conns("200:warning"), "tenants": ["db-b"],
         "field_changes": [{"field": "threshold", "old": "150:warning", "new": "200:warning"}]}]}),
    # ── routing ──
    ("own-route", _sub("db-b.yaml", 'repeat_interval: "4h"', 'repeat_interval: "2h"'), 1,
     {**_settings(["db-b"], ("_routing.repeat_interval", "4h", "2h", "modified")),
      "route_changes": [{"change": "changed", "fields": {"repeat_interval": _pair("4h", "2h")},
                         "tenants": ["db-b"], "paths": [_node("db-b")]}]}),
    # a credential field: that it changed, never what it was
    ("own-receiver", _sub("db-b.yaml", "db-b.example.com/alerts", "db-b.example.com/v2"), 1,
     {**_settings(["db-b"], ("_routing.receiver.url", "<redacted>", "<redacted>", "modified")),
      "receiver_changes": [{"change": "changed", "fields": {"webhook_configs.0.url": HIDDEN},
                            "receivers": ["tenant-db-b"], "tenants": ["db-b"]}]}),
    ("routing-profile", _sub("examples/_routing_profiles.yaml", "    repeat_interval: 1h", "    repeat_interval: 30m"), 1,
     {"route_changes": [{"change": "changed", "fields": {"repeat_interval": _pair("1h", "30m")},
                         "tenants": ["mongo-prod", "redis-prod"],
                         "paths": [_node("mongo-prod"), _node("redis-prod")]}],
      **_platform("routing_profiles", "examples/_routing_profiles.yaml")}),
    # ── no effect: exit 0, and a note where a platform file changed ──
    ("comment-only", _sub("db-a.yaml", MYSQL_A, MYSQL_A.rstrip("\n") + "  # reviewed\n"), 0, {}),
    ("file-renamed", lambda d: (d / "examples/es-prod.yaml").rename(d / "examples/elasticsearch.yaml"), 0, {}),
    ("built-in-default-written-out",
     _sub("_defaults.yaml", "\ndimensions:\n", "\ndefaults:\n  container_memory: 85\n\ndimensions:\n"), 0,
     _platform("defaults", status=cd.SETTING_NO_EFFECT)),
    ("domain-policy-tightened", _sub("examples/_domain_policy.yaml", "max_repeat_interval: 12h", "max_repeat_interval: 6h"), 0,
     _platform("domain_policies", "examples/_domain_policy.yaml", cd.SETTING_CHECKED)),
]

# Sections no case above fills, and where each is held instead.
ELSEWHERE = {
    "tenants_added": "test_a_tenant_added_or_removed_is_reported_whole",
    "tenants_removed": "test_a_tenant_added_or_removed_is_reported_whole",
    "inhibit_changes": "test_a_tenant_out_of_severity_dedup_changes_its_inhibit_rules_alone",
    "uncovered_files": "test_a_platform_key_no_render_reads_is_named",
    "base_refused": "the base side, not the PR's change: test_render_diff.py",
    "dropped_key_changes": "a label set client_golang rejects; built by hand in test_config_diff.py",
    "other_served_changes": "a served-values field no section reads; there is none today",
}


def _report(tmp_path: Path, edit) -> dict:
    old, new = tmp_path / "old", tmp_path / "new"
    shutil.copytree(SAMPLE, old)
    shutil.copytree(SAMPLE, new)
    edit(new)
    p = subprocess.run(
        [sys.executable, "-X", "utf8", cd.__file__, "--old-dir", str(old), "--new-dir", str(new),
         "--at", AT, "--format", "json"],
        capture_output=True, encoding="utf-8", errors="replace", timeout=300, check=False)
    assert p.returncode in (0, 1), p.stderr
    doc = json.loads(p.stdout)
    assert doc["exit_code"] == p.returncode
    assert {v["status"] for v in doc["views"].values()} == {"computed"}, doc["views"]
    return doc


def _sections(doc: dict) -> dict:
    """The report's list sections that hold something."""
    got = {k: v for k, v in doc.items() if isinstance(v, list) and v}
    if "platform_settings" in got:
        got["platform_settings"] = [(r["file"], r["key"], r["status"]) for r in got["platform_settings"]]
    return got


@pytest.mark.parametrize("edit, rc, want", [c[1:] for c in CASES], ids=[c[0] for c in CASES])
def test_the_report_holds_the_injected_change_and_nothing_else(tmp_path, edit, rc, want) -> None:
    doc = _report(tmp_path, edit)
    assert _sections(doc) == want
    assert doc["exit_code"] == rc


def _built_in_defaults() -> dict:
    """What a tenant that sets nothing is served, read from the registry, not from a render."""
    keys = yaml.safe_load((ROOT / "rule-packs/threshold-registry.yaml").read_text(encoding="utf-8"))["keys"]
    return {k: v["value"] for k, v in keys.items() if v.get("arming") == "default"}


@pytest.mark.parametrize("added", [True, False], ids=["added", "removed"])
def test_a_tenant_added_or_removed_is_reported_whole(tmp_path, added) -> None:
    """Its thresholds (its own values over the defaults), its two routes and its
    receiver, all from `_routing_defaults`, each once and for that tenant alone."""
    tenant, own = (("zz-new", {"container_cpu": 61}) if added
                   else ("es-prod", {"es_pending_tasks": 50, "es_search_latency_ms": 1000}))
    change = "added" if added else "removed"

    def edit(d: Path) -> None:
        if added:
            (d / "zz-new.yaml").write_text(f'tenants:\n  {tenant}:\n    container_cpu: "61"\n', encoding="utf-8")
        else:
            (d / "examples/es-prod.yaml").unlink()

    def side(value):
        return _pair(None, value) if added else _pair(value, None)

    def sides(values: dict) -> dict:
        return {k: side(v) for k, v in values.items()}

    doc = _report(tmp_path, edit)
    receiver = f"tenant-{tenant}"
    assert _sections(doc) == {
        f"tenants_{change}": [tenant],
        "threshold_changes": [{"key": k, **side(v), "change": change, "tenants": [tenant]}
                              for k, v in sorted({**_built_in_defaults(), **own}.items())],
        "route_changes": [
            {"change": change, "fields": sides({"receiver": receiver}), "tenants": [tenant],
             "paths": [['component="custom", da_migrated=""', *_node(tenant)]]},
            {"change": change, "tenants": [tenant], "paths": [_node(tenant)],
             "fields": sides({"receiver": receiver, "group_by": ["alertname", "tenant"], "group_wait": "30s",
                              "group_interval": "5m", "repeat_interval": "4h"})}],
        "receiver_changes": [
            {"change": change, "receivers": [receiver], "tenants": [tenant],
             "fields": sides({"name": receiver, "email_configs.0.to": "dba-oncall@example.com",
                              "email_configs.0.from": "alerting@example.com",
                              "email_configs.0.smarthost": "smtp.example.com:587"})}],
    }
    assert doc["exit_code"] == 1


def test_a_tenant_out_of_severity_dedup_changes_its_inhibit_rules_alone(tmp_path) -> None:
    """The dedup rule comes in two, with and without `da_cluster`; each is
    replaced by itself plus the tenant's exclusion."""
    def rule(da_cluster: str, equal: list, *excluded: str) -> dict:
        both = [da_cluster, 'metric_group=~".+"', 'tenant=~".+"']
        return {"equal": equal,
                "source_matchers": sorted([*both, 'da_migrated=""', 'severity="critical"']),
                "target_matchers": [*sorted([*both, 'alert_source!="platform"', 'severity="warning"']), *excluded]}

    doc = _report(tmp_path, _add_to_db_a('    _severity_dedup: "disable"\n'))
    want = [{"change": change, "rule": rule(*variant, *excluded), "tenants": ["db-a"]}
            for variant in (('da_cluster=~".+"', ["tenant", "metric_group", "da_cluster"]),
                            ('da_cluster=""', ["tenant", "metric_group"]))
            for change, excluded in (("removed", ()), ("added", ('tenant!~"db-a"',)))]
    assert _sections(doc) == {
        **_settings(["db-a"], ("_severity_dedup", "enable", "disable", "modified")), "inhibit_changes": want}
    assert doc["exit_code"] == 1


def test_a_platform_key_no_render_reads_is_named(tmp_path) -> None:
    """說不準的寧可列出來、結束碼 1，不寫成沒有變更（ADR-204 §3）。"""
    doc = _report(tmp_path, _sub("_defaults.yaml", "\ndimensions:\n", "\nmax_metrics_per_tenant: 999\n\ndimensions:\n"))
    assert _sections(doc) == {**_platform("max_metrics_per_tenant", status=cd.SETTING_NOT_COMPARED),
                              "uncovered_files": ["_defaults.yaml"]}
    assert doc["exit_code"] == 1


def test_every_section_has_an_injection(tmp_path) -> None:
    sections = {k for k, v in _report(tmp_path, lambda d: None).items() if isinstance(v, list)}
    filled = {k for *_, want in CASES for k in want}
    assert filled | set(ELSEWHERE) == sections
    assert not filled & set(ELSEWHERE)
