#!/usr/bin/env python3
"""Tests for onboard_platform.py — Reverse analysis engine for Dynamic Alerting onboarding.

pytest style：使用 plain assert + conftest fixtures。
"""
import csv
import os
import tempfile

import pytest

from _platform_fs import symlink_or_skip  # noqa: E402
import yaml

from factories import make_am_config, make_am_receiver, write_yaml
from onboard_platform import (
    AlertmanagerConfigError,
    PrometheusConfigError,
    parse_alertmanager_config,
    flatten_route_tree,
    reverse_map_receiver,
    analyze_alertmanager,
    generate_tenant_routing_yamls,
    _extract_tenant_from_matchers,
    _check_timing_guardrails,
    classify_rule,
    _alert_core,
    _enrich_parsed_result,
    extract_threshold_candidates,
    alert_pattern_lines,
    analyze_rule_files,
    generate_defaults_from_candidates,
    _render_critical_suggestion,
    write_migration_csv,
    platform_alerts_cell,
    parse_scrape_configs,
    analyze_relabel_configs,
    analyze_scrape_configs,
    scan_rule_files,
    write_outputs,
    _build_onboard_hints,
    DEFAULT_TENANT_LABEL,
    _CONFD_DIR,
)

#: da-read's fixed sentence for a refusal by Alertmanager's loader (#3703).
_LOADER_REFUSED = "refused by Alertmanager's config loader (its reason is not printed"


# ============================================================
# Phase 1: Alertmanager Reverse Analysis
# ============================================================

class TestParseAlertmanagerConfig:
    """parse_alertmanager_config() 各種輸入格式。"""

    def test_raw_alertmanager_yaml(self, config_dir):
        """Alertmanager 原始 YAML 正確解析。"""
        path = write_yaml(config_dir, "am.yaml", yaml.dump({
            "route": {"receiver": "default", "group_by": ["alertname"]},
            "receivers": [{"name": "default"}],
        }))
        result = parse_alertmanager_config(path)
        assert result is not None
        assert "route" in result
        assert "receivers" in result

    def test_configmap_wrapped(self, config_dir):
        """ConfigMap with data.alertmanager.yml string."""
        inner = yaml.dump({
            "route": {"receiver": "default"},
            "receivers": [{"name": "default"}],
        })
        path = write_yaml(config_dir, "cm.yaml", yaml.dump({
            "apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "am"},
            "data": {"alertmanager.yml": inner},
        }))
        result = parse_alertmanager_config(path)
        assert result is not None
        assert "route" in result

    # #3206（ADR-203 §12）：讀不了就拋 AlertmanagerConfigError、點名原因，不回 None——
    # 「讀不了」不能變成「沒有租戶」。

    def test_invalid_file(self, config_dir):
        """不是 Alertmanager 設定的檔：拒收，原因是 Alertmanager 載入函式的。"""
        path = write_yaml(config_dir, "bad.yaml", "just a string\n")
        with pytest.raises(AlertmanagerConfigError) as exc_info:
            parse_alertmanager_config(path)
        assert "Alertmanager's config loader cannot read" in str(exc_info.value)
        assert any("cannot unmarshal" in ln for ln in exc_info.value.detail_lines), (
            exc_info.value.detail_lines)

    def test_nonexistent_file(self):
        """不存在的檔案：拒收並點名。"""
        with pytest.raises(AlertmanagerConfigError, match="cannot read /nonexistent/path.yaml"):
            parse_alertmanager_config("/nonexistent/path.yaml")

    def test_empty_file(self, config_dir):
        """空檔案：Alertmanager 拒收（no route provided）。"""
        path = write_yaml(config_dir, "empty.yaml", "")
        with pytest.raises(AlertmanagerConfigError) as exc_info:
            parse_alertmanager_config(path)
        assert any(_LOADER_REFUSED in ln for ln in exc_info.value.detail_lines)

    def test_receivers_without_route_is_refused(self, config_dir):
        """#3206：只有 receivers、沒有 route 的設定 Alertmanager 拒收；以前當成可分析。"""
        path = write_yaml(config_dir, "am.yaml", "receivers:\n  - name: default\n")
        with pytest.raises(AlertmanagerConfigError) as exc_info:
            parse_alertmanager_config(path)
        assert any(_LOADER_REFUSED in ln for ln in exc_info.value.detail_lines), (
            exc_info.value.detail_lines)

    def test_unknown_key_is_refused(self, config_dir):
        """Alertmanager 以 strict 解碼：不認得的鍵拒收。"""
        path = write_yaml(config_dir, "am.yaml",
                          "route: {receiver: d}\nreceivers: [{name: d}]\ntenants: {}\n")
        with pytest.raises(AlertmanagerConfigError) as exc_info:
            parse_alertmanager_config(path)
        assert any(_LOADER_REFUSED in ln for ln in exc_info.value.detail_lines)

    def test_match_value_is_alertmanagers_reading(self, config_dir):
        """`match: {tenant: 010}` 在 Alertmanager 是字串 "010"（欄位是字串、yaml.v2 取原文）。"""
        path = write_yaml(config_dir, "am.yaml", (
            "route:\n  receiver: d\n  routes:\n    - receiver: d\n      match: {tenant: 010}\n"
            "receivers: [{name: d}]\n"))
        result = parse_alertmanager_config(path)
        assert result["route"]["routes"][0]["match"] == {"tenant": "010"}

    @pytest.mark.parametrize("matcher", [
        "{tenant=t1, severity=page}", "tenant=t1,severity=page", 'tenant="t1"', "tenant=~t1"])
    def test_matchers_in_alertmanagers_normal_form_find_the_tenant(self, config_dir, matcher):
        """#3206：da-read 印的是 Alertmanager 正規化後的 matchers（拆開、排序、值加引號：
        `severity="page"`、`tenant="t1"`），租戶照樣找得到。"""
        path = write_yaml(config_dir, "am.yaml", (
            "route:\n  receiver: d\n  routes:\n    - receiver: r1\n"
            f"      matchers: ['{matcher}']\n"
            "receivers:\n  - name: d\n  - name: r1\n"
            "    webhook_configs: [{url: 'https://h.example/x'}]\n"))
        cfg = parse_alertmanager_config(path)
        matchers = cfg["route"]["routes"][0]["matchers"]
        assert all('"' in m for m in matchers) and matchers == sorted(matchers), matchers
        routings, _summary = analyze_alertmanager(cfg)
        assert set(routings) == {"t1"}, routings

    def test_configmap_two_layers(self, config_dir):
        """外層以 Kubernetes 讀法取出字串，內層經 stdin 交給 Alertmanager 的載入函式：
        外層的 `x: 010` 是 8（Kubernetes），內層的 `tenant: 010` 是 "010"（Alertmanager）。"""
        path = write_yaml(config_dir, "cm.yaml", (
            "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: am\n  labels: {x: '1'}\n"
            "data:\n  alertmanager.yml: |\n"
            "    route:\n      receiver: d\n      routes:\n        - receiver: d\n"
            "          match: {tenant: 010}\n    receivers: [{name: d}]\n"))
        result = parse_alertmanager_config(path)
        assert result == {"route": {"receiver": "d", "routes": [
            {"receiver": "d", "match": {"tenant": "010"}}]}, "receivers": [{"name": "d"}]}

    def test_configmap_among_several_documents(self, config_dir):
        """多份文件的檔：取持有 alertmanager.yml 的那份 ConfigMap。"""
        path = write_yaml(config_dir, "cm.yaml", (
            "apiVersion: v1\nkind: Namespace\nmetadata: {name: monitoring}\n---\n"
            "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: am}\n"
            "data:\n  alertmanager.yml: |\n    route: {receiver: d}\n    receivers: [{name: d}]\n"))
        assert parse_alertmanager_config(path) == {
            "route": {"receiver": "d"}, "receivers": [{"name": "d"}]}

    def test_configmap_without_the_key_is_refused(self, config_dir):
        path = write_yaml(config_dir, "cm.yaml", (
            "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: am}\n"
            "data:\n  other.yml: 'x'\n"))
        with pytest.raises(AlertmanagerConfigError, match="no `data.alertmanager.yml` key"):
            parse_alertmanager_config(path)

    def test_configmap_whose_value_is_not_a_string_is_refused(self, config_dir):
        """data 的值不是字串：kubectl 拒收這種 ConfigMap，這裡也拒收。"""
        path = write_yaml(config_dir, "cm.yaml", (
            "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: am}\n"
            "data:\n  alertmanager.yml:\n    route: {receiver: d}\n"))
        with pytest.raises(AlertmanagerConfigError, match="is not a string"):
            parse_alertmanager_config(path)

    def test_only_written_receiver_fields_are_copied(self, config_dir):
        """`da-read` 只印原文寫了的鍵：Alertmanager 補的預設值與 global 帶進的值不會被
        reverse_map_receiver 抄走；secret 照原值。"""
        path = write_yaml(config_dir, "am.yaml", (
            "global: {slack_api_url: 'https://hooks.slack.com/services/T/B/global'}\n"
            "route: {receiver: s}\n"
            "receivers:\n  - name: s\n    slack_configs: [{channel: '#a'}]\n"
            "  - name: w\n    webhook_configs: [{url: 'https://h.example/x?token=s3cret'}]\n"))
        result = parse_alertmanager_config(path)
        assert result["receivers"][0] == {"name": "s", "slack_configs": [{"channel": "#a"}]}
        assert result["receivers"][1]["webhook_configs"] == [
            {"url": "https://h.example/x?token=s3cret"}]

    def test_missing_da_read_is_an_error(self, config_dir, monkeypatch, tmp_path):
        """找不到 da-read：拒收並說明怎麼取得，不回「沒有設定」。"""
        monkeypatch.delenv("DA_READ_BINARY", raising=False)
        monkeypatch.setenv("PATH", str(tmp_path))
        path = write_yaml(config_dir, "am.yaml", "route: {receiver: d}\nreceivers: [{name: d}]\n")
        with pytest.raises(AlertmanagerConfigError, match="da-read was not found"):
            parse_alertmanager_config(path)

    def test_main_names_the_refusal(self, config_dir, monkeypatch, capsys):
        """main：拒收時 rc 2，stderr 帶 da-read 的固定句（#3703：載入器的原因會引出設定值，不印）。"""
        import onboard_platform as op
        path = write_yaml(config_dir, "am.yaml", "receivers:\n  - name: default\n")
        monkeypatch.setattr("sys.argv", ["onboard_platform.py", "--alertmanager-config", path,
                                         "--dry-run"])
        with pytest.raises(SystemExit) as exc_info:
            op.main()
        assert exc_info.value.code == 2
        err = capsys.readouterr().err
        assert _LOADER_REFUSED in err and "no routes provided" not in err, err


class TestExtractTenantFromMatchers:
    """從 Alertmanager matchers 提取租戶標籤。"""

    def test_exact_match(self):
        """完全相符的租戶 matcher 正確提取。"""
        assert _extract_tenant_from_matchers(['tenant="db-a"'], "tenant") == "db-a"

    def test_regex_exact(self):
        """Regex matcher that is actually exact (no regex chars)."""
        assert _extract_tenant_from_matchers(['tenant=~"db-b"'], "tenant") == "db-b"

    def test_true_regex_skipped(self):
        """True regex patterns should be skipped."""
        assert _extract_tenant_from_matchers(['tenant=~"db-.*"'], "tenant") is None

    def test_custom_label(self):
        """自訂標籤名稱的租戶提取。"""
        assert _extract_tenant_from_matchers(['instance="prod-1"'], "instance") == "prod-1"

    def test_no_tenant_matcher(self):
        """找不到租戶 matcher 回傳 None。"""
        assert _extract_tenant_from_matchers(['severity="critical"'], "tenant") is None

    def test_empty_matchers(self):
        """空或無效 matchers 回傳 None。"""
        assert _extract_tenant_from_matchers([], "tenant") is None
        assert _extract_tenant_from_matchers(None, "tenant") is None


class TestFlattenRouteTree:
    """展平 Alertmanager 路由樹結構。"""

    def test_simple_flat(self):
        """簡單路由樹展平成平面列表。"""
        route = {
            "receiver": "default",
            "routes": [
                {"matchers": ['tenant="db-a"'], "receiver": "tenant-db-a"},
                {"matchers": ['tenant="db-b"'], "receiver": "tenant-db-b"},
            ],
        }
        flat = flatten_route_tree(route)
        tenants = sorted(r["tenant"] for r in flat if r["tenant"])
        assert tenants == ["db-a", "db-b"]

    def test_nested_routes(self):
        """巢狀路由結構正確展平。"""
        route = {
            "receiver": "default",
            "routes": [{
                "matchers": ['tenant="db-a"'],
                "receiver": "tenant-db-a",
                "routes": [{
                    "matchers": ['severity="critical"'],
                    "receiver": "tenant-db-a-critical",
                }],
            }],
        }
        flat = flatten_route_tree(route)
        assert len(flat) >= 2

    def test_continue_flag(self):
        """continue 旗標正確保留。"""
        route = {"receiver": "platform", "continue": True, "routes": []}
        flat = flatten_route_tree(route)
        assert flat[0]["continue_flag"] is True

    def test_legacy_match_format(self):
        """舊版 match 格式相容。"""
        route = {
            "receiver": "default",
            "routes": [{"match": {"tenant": "db-a"}, "receiver": "tenant-db-a"}],
        }
        flat = flatten_route_tree(route)
        tenants = [r["tenant"] for r in flat if r["tenant"]]
        assert "db-a" in tenants

    def test_empty_route(self):
        """空路由回傳空列表。"""
        assert flatten_route_tree({}) == []

    def test_custom_tenant_label(self):
        """自訂租戶標籤名稱的展平。"""
        route = {
            "receiver": "default",
            "routes": [{"matchers": ['cluster="prod"'], "receiver": "cluster-prod"}],
        }
        flat = flatten_route_tree(route, tenant_label="cluster")
        tenants = [r["tenant"] for r in flat if r["tenant"]]
        assert "prod" in tenants


class TestReverseMapReceiver:
    """逆向映射 Alertmanager receiver 設定。"""

    @pytest.mark.parametrize("name,rtype,config_key,config,expected_type,extra_check", [
        ("tenant-db-a", "webhook", "webhook_configs",
         [{"url": "https://hook.example.com"}],
         "webhook", ("url", "https://hook.example.com")),
        ("team-slack", "slack", "slack_configs",
         [{"api_url": "https://hooks.slack.com/services/T/B/X", "channel": "#alerts"}],
         "slack", ("channel", "#alerts")),
        ("dba-email", "email", "email_configs",
         [{"to": "dba@example.com", "smarthost": "smtp.example.com:587"}],
         "email", ("to", "dba@example.com")),
        ("oncall-pd", "pagerduty", "pagerduty_configs",
         [{"service_key": "abc123"}],
         "pagerduty", None),
        ("noc-teams", "teams", "msteams_configs",
         [{"webhook_url": "https://outlook.office.com/webhook/test"}],
         "teams", None),
    ], ids=["webhook", "slack", "email", "pagerduty", "teams"])
    def test_receiver_type(self, name, rtype, config_key, config, expected_type, extra_check):
        """各 receiver 類型正確逆向映射。"""
        receivers = [{"name": name, config_key: config}]
        result = reverse_map_receiver(receivers, name)
        assert result is not None
        assert result["type"] == expected_type
        if extra_check:
            key, val = extra_check
            assert result[key] == val

    def test_missing_receiver(self):
        """找不到的 receiver 回傳 None。"""
        assert reverse_map_receiver([{"name": "other"}], "missing") is None

    def test_empty_receivers(self):
        """空或無效 receivers 回傳 None。"""
        assert reverse_map_receiver([], "any") is None
        assert reverse_map_receiver(None, "any") is None


# ── Alertmanager integration ─────────────────────────────────

class TestAnalyzeAlertmanager:
    """分析 Alertmanager 配置並提取租戶路由資訊。"""

    def test_basic_tenant_extraction(self):
        """基本租戶路由提取與分析。"""
        am = make_am_config(
            routes=[{"matchers": ['tenant="db-a"'], "receiver": "tenant-db-a",
                     "group_wait": "30s", "repeat_interval": "4h"}],
            receivers=[
                {"name": "default"},
                make_am_receiver("tenant-db-a", url="https://hook.example.com"),
            ],
        )
        routings, summary = analyze_alertmanager(am)
        assert "db-a" in routings
        assert routings["db-a"]["receiver"]["type"] == "webhook"
        assert summary["tenant_routes"] == 1

    def test_platform_enforced_route_skipped(self):
        """平台強制路由被正確跳過。"""
        am = make_am_config(
            routes=[
                {"receiver": "platform-noc", "continue": True},
                {"matchers": ['tenant="db-a"'], "receiver": "tenant-db-a"},
            ],
            receivers=[
                {"name": "default"},
                make_am_receiver("platform-noc", url="https://noc.example.com"),
                make_am_receiver("tenant-db-a", url="https://a.example.com"),
            ],
        )
        routings, summary = analyze_alertmanager(am)
        assert "db-a" in routings
        assert len(summary["skipped_routes"]) >= 1

    def test_timing_guardrail_warnings(self):
        """時序機制警告正確偵測。"""
        am = make_am_config(
            routes=[{"matchers": ['tenant="db-a"'], "receiver": "tenant-db-a",
                     "group_wait": "1s"}],
            receivers=[
                {"name": "default"},
                make_am_receiver("tenant-db-a", url="https://a.example.com"),
            ],
        )
        _, summary = analyze_alertmanager(am)
        assert any("below" in w.lower() for w in summary["warnings"])

    def test_severity_dedup_detection(self):
        """嚴重度 dedup 機制正確偵測。"""
        am = make_am_config(
            routes=[{"matchers": ['tenant="db-a"'], "receiver": "tenant-db-a"}],
            receivers=[
                {"name": "default"},
                make_am_receiver("tenant-db-a", url="https://a.example.com"),
            ],
            inhibit_rules=[{
                "source_matchers": ['severity="critical"', 'metric_group=~".+"', 'tenant="db-a"'],
                "target_matchers": ['severity="warning"', 'metric_group=~".+"', 'tenant="db-a"'],
                "equal": ["metric_group"],
            }],
        )
        _, summary = analyze_alertmanager(am)
        assert summary["dedup_tenants"].get("db-a") == "enable"

    def test_global_dedup_rule_reads_back_enable_and_disable(self):
        """#3899：一條全域規則；`tenant!~` 清單裡的租戶推回 disable，其餘有路由的推回 enable。"""
        am = make_am_config(
            routes=[{"matchers": ['tenant="ta"'], "receiver": "tenant-ta"},
                    {"matchers": ['tenant="tb"'], "receiver": "tenant-tb"}],
            receivers=[
                {"name": "default"},
                make_am_receiver("tenant-ta", url="https://a.example.com"),
                make_am_receiver("tenant-tb", url="https://b.example.com"),
            ],
            inhibit_rules=[{
                "source_matchers": ['severity="critical"', 'metric_group=~".+"', 'tenant=~".+"'],
                "target_matchers": ['severity="warning"', 'metric_group=~".+"', 'tenant=~".+"', 'tenant!~"tb|tz"'],
                "equal": ["tenant", "metric_group"],
            }],
        )
        _, summary = analyze_alertmanager(am)
        assert summary["dedup_tenants"] == {"ta": "enable", "tb": "disable"}

    def test_global_dedup_rule_without_exclusions_is_enable_for_all(self):
        am = make_am_config(
            routes=[{"matchers": ['tenant="ta"'], "receiver": "tenant-ta"}],
            receivers=[{"name": "default"}, make_am_receiver("tenant-ta", url="https://a.example.com")],
            inhibit_rules=[{
                "source_matchers": ['severity="critical"', 'metric_group=~".+"', 'tenant=~".+"'],
                "target_matchers": ['severity="warning"', 'metric_group=~".+"', 'tenant=~".+"'],
                "equal": ["tenant", "metric_group"],
            }],
        )
        _, summary = analyze_alertmanager(am)
        assert summary["dedup_tenants"] == {"ta": "enable"}

    def test_a_non_literal_exclusion_infers_nothing(self):
        am = make_am_config(
            routes=[{"matchers": ['tenant="ta"'], "receiver": "tenant-ta"}],
            receivers=[{"name": "default"}, make_am_receiver("tenant-ta", url="https://a.example.com")],
            inhibit_rules=[{
                "source_matchers": ['severity="critical"', 'metric_group=~".+"', 'tenant=~".+"'],
                "target_matchers": ['severity="warning"', 'metric_group=~".+"', 'tenant!~"t.*"'],
                "equal": ["tenant", "metric_group"],
            }],
        )
        _, summary = analyze_alertmanager(am)
        assert summary["dedup_tenants"] == {}

    def test_custom_tenant_label(self):
        """自訂租戶標籤名稱的分析。"""
        am = make_am_config(
            routes=[{"matchers": ['cluster="prod-1"'], "receiver": "cluster-prod-1"}],
            receivers=[
                {"name": "default"},
                make_am_receiver("cluster-prod-1", url="https://p.example.com"),
            ],
        )
        routings, _ = analyze_alertmanager(am, tenant_label="cluster")
        assert "prod-1" in routings

    def test_multiple_tenants(self):
        """多個租戶同時分析。"""
        am = make_am_config(
            routes=[
                {"matchers": ['tenant="db-a"'], "receiver": "tenant-db-a"},
                {"matchers": ['tenant="db-b"'], "receiver": "tenant-db-b"},
            ],
            receivers=[
                {"name": "default"},
                make_am_receiver("tenant-db-a", url="https://a.example.com"),
                make_am_receiver("tenant-db-b", "slack", url="https://slack.example.com"),
            ],
        )
        routings, summary = analyze_alertmanager(am)
        assert summary["tenant_routes"] == 2
        assert routings["db-a"]["receiver"]["type"] == "webhook"
        assert routings["db-b"]["receiver"]["type"] == "slack"

    _RECEIVERS = [
        {"name": "default"},
        make_am_receiver("tenant-t1", url="https://main.example.com"),
        make_am_receiver("tenant-t1-override-0", url="https://ovr.example.com"),
    ]

    def test_nested_subroute_does_not_replace_tenant_default(self):
        """#2252: sub-routes nested under the tenant route are flattened AFTER
        it; the tenant's default must still be the tenant route's receiver."""
        am = make_am_config(
            routes=[{"matchers": ['tenant="t1"'], "receiver": "tenant-t1",
                     "repeat_interval": "4h",
                     "routes": [{"matchers": ['alertname="DiskFull"'],
                                 "receiver": "tenant-t1-override-0",
                                 "repeat_interval": "1h"}]}],
            receivers=self._RECEIVERS,
        )
        routings, summary = analyze_alertmanager(am)
        assert routings["t1"]["receiver"]["url"] == "https://main.example.com"
        assert routings["t1"]["repeat_interval"] == "4h"
        assert {"receiver": "tenant-t1-override-0",
                "reason": "narrower route of tenant 't1' "
                          "(per-alert routing is not reverse-mapped)",
                } in summary["skipped_routes"]

    def test_flat_sibling_subroute_still_loses_to_tenant_route(self):
        """Pre-#2252 flat layout (override sibling BEFORE the tenant route)
        keeps resolving to the tenant route's receiver."""
        am = make_am_config(
            routes=[{"matchers": ['tenant="t1"', 'alertname="DiskFull"'],
                     "receiver": "tenant-t1-override-0"},
                    {"matchers": ['tenant="t1"'], "receiver": "tenant-t1"}],
            receivers=self._RECEIVERS,
        )
        routings, _ = analyze_alertmanager(am)
        assert routings["t1"]["receiver"]["url"] == "https://main.example.com"

    def test_per_tenant_enforced_route_keeps_its_skip_reason(self):
        """A `continue: true` route of the tenant that loses the tie is
        reported as enforced routing, not as a narrower sub-route."""
        am = make_am_config(
            routes=[{"matchers": ['tenant="t1"'], "receiver": "tenant-t1",
                     "continue": True},
                    {"matchers": ['tenant="t1"'], "receiver": "tenant-t1"}],
            receivers=self._RECEIVERS,
        )
        _, summary = analyze_alertmanager(am)
        tenant_skips = [s for s in summary["skipped_routes"]
                        if s["receiver"] == "tenant-t1"]
        assert tenant_skips == [{
            "receiver": "tenant-t1",
            "reason": "platform/continue route (likely enforced routing)"}]

    def test_later_continue_route_is_not_the_tenant_default(self):
        """A `continue: true` route AFTER the tenant route, with the same
        matcher count, must not win the tie and become the default."""
        am = make_am_config(
            routes=[{"matchers": ['tenant="t1"'], "receiver": "tenant-t1"},
                    {"matchers": ['tenant="t1"'],
                     "receiver": "tenant-t1-override-0", "continue": True}],
            receivers=self._RECEIVERS,
        )
        routings, _ = analyze_alertmanager(am)
        assert routings["t1"]["receiver"]["url"] == "https://main.example.com"


class TestCheckTimingGuardrails:
    """檢查時序機制的有效性。"""

    def test_valid_timing(self):
        """有效時序值無警告。"""
        val, warn = _check_timing_guardrails("30s", "group_wait")
        assert val == "30s"
        assert warn is None

    def test_below_minimum(self):
        """低於最小值的警告。"""
        val, warn = _check_timing_guardrails("1s", "group_wait")
        assert warn is not None
        assert "below" in warn

    def test_above_maximum(self):
        """超過最大值的警告。"""
        val, warn = _check_timing_guardrails("100h", "repeat_interval")
        assert warn is not None
        assert "above" in warn

    def test_none_value(self):
        """None 值無警告。"""
        val, warn = _check_timing_guardrails(None, "group_wait")
        assert val is None
        assert warn is None


class TestGenerateTenantRoutingYamls:
    """產生租戶路由 YAML 設定。"""

    def test_basic_generation(self):
        """基本路由 YAML 產生。"""
        routings = {
            "db-a": {
                "receiver": {"type": "webhook", "url": "https://a.example.com"},
                "group_wait": "30s",
            },
        }
        result = generate_tenant_routing_yamls(routings)
        assert "db-a" in result
        parsed = yaml.safe_load(result["db-a"])
        assert parsed["tenants"]["db-a"]["_routing"]["receiver"]["type"] == "webhook"


# ============================================================
# Phase 2: Rule File Analysis
# ============================================================

class TestClassifyRule:
    """分類告警規則類型。"""

    def test_recording_rule(self):
        """錄製規則正確分類。"""
        assert classify_rule({"record": "foo:bar:max"}) == "recording"

    def test_alert_rule(self):
        """告警規則正確分類。"""
        assert classify_rule({"alert": "HighCPU"}) == "alert"

    def test_unknown_rule(self):
        """未知規則類型正確分類。"""
        assert classify_rule({"comment": "test"}) == "unknown"


class TestAlertCore:
    """_alert_core()：在語法樹上取出要切門檻的那一段（#4215，取代以 regex 清理文字）。"""

    @staticmethod
    def _core(expr):
        import _lib_consumer_read as cr
        tree = cr.promql_shape_each([expr], raise_refused=True)[0]
        node = _alert_core(tree)
        return expr.encode("utf-8")[node["start"]:node["end"]].decode("utf-8")

    def test_multiline_kept_as_written(self):
        """多行運算式不必合併：offset 指向原式。"""
        assert self._core("cpu_usage\n  > 80") == "cpu_usage\n  > 80"

    def test_remove_unless_maintenance(self):
        """剝掉讀 user_state_filter 的 unless 子句。"""
        expr = 'metric > 50 unless on(tenant) (user_state_filter{flag="maintenance"} == 1)'
        assert self._core(expr) == "metric > 50"

    def test_an_unless_on_another_metric_is_kept(self):
        expr = 'metric > 50 unless on(tenant) other_metric'
        assert self._core(expr) == expr

    def test_a_mixed_unless_is_kept(self):
        """#4298 review: a right side that reads another metric beside
        user_state_filter is another exclusion — not stripped."""
        expr = 'cpu > 80 unless on(tenant) (other_metric or user_state_filter{flag="maintenance"} == 1)'
        assert self._core(expr) == expr

    def test_an_unless_with_an_unnamed_selector_is_kept(self):
        """#4298 review: `{job="db"}` names no metric, yet it is another exclusion."""
        expr = 'cpu > 80 unless on(tenant) (user_state_filter{flag="maintenance"} == 1 or {job="db"})'
        assert self._core(expr) == expr

    def test_unwrap_parens(self):
        """剝掉外層括號（含巢狀）。"""
        assert self._core("((cpu > 80))") == "cpu > 80"
        assert self._core("(max(cpu{job='test'}) > 80)") == "max(cpu{job='test'}) > 80"

    def test_or_is_kept(self):
        """不是單一括號節點的不剝。"""
        expr = "(cpu > 80) or (mem > 90)"
        assert self._core(expr) == expr

    def test_a_paren_inside_a_label_value_does_not_count(self):
        """regex 清理數括號會被 label 值裡的括號騙；語法樹不會。"""
        assert self._core('(x{a=")"} > 1)') == 'x{a=")"} > 1'


class TestExtractThresholdCandidates:
    """提取閾值候選值。"""

    def test_simple_threshold(self):
        """簡單閾值運算式提取。"""
        rule = {
            "alert": "HighConnections",
            "expr": "mysql_connections > 100",
            "labels": {"severity": "warning"},
        }
        result = extract_threshold_candidates(rule)
        if result["status"] != "unparseable":
            assert result["threshold_value"] == "100"
            assert result["operator"] == ">"
            assert result["severity"] == "warning"

    def test_platform_alerts_come_from_the_readers(self):
        """#4519: which platform alerts read the rule's metric is the rule
        packs' answer (injected here), not a dictionary entry."""
        rule = {"alert": "HighConnections",
                "expr": "mysql_global_status_threads_connected > 100"}
        asked = []

        def readers(metric):
            asked.append(metric)
            return {"MariaDBHighConnections": ("mysql_connection_usage_percent",)}
        result = extract_threshold_candidates(rule, readers)
        assert asked == ["mysql_global_status_threads_connected"]
        assert result["platform_alerts"] == {
            "MariaDBHighConnections": ("mysql_connection_usage_percent",)}

    def test_platform_alerts_from_the_real_rule_packs(self, da_read_env):
        rule = {"alert": "HighConnections",
                "expr": "mysql_global_status_threads_connected > 100"}
        assert "MariaDBHighConnections" in extract_threshold_candidates(rule)["platform_alerts"]

    def test_unparseable_expr(self):
        """無法解析的運算式標記為 unparseable。"""
        rule = {
            "alert": "ComplexAlert",
            "expr": "absent(up{job='test'})",
            "labels": {"severity": "critical"},
        }
        assert extract_threshold_candidates(rule)["status"] == "unparseable"

    def test_severity_extraction(self):
        """嚴重度標籤正確提取。"""
        rule = {"alert": "CriticalCPU", "expr": "cpu_usage > 95",
                "labels": {"severity": "critical"}}
        assert extract_threshold_candidates(rule)["severity"] == "critical"

    def test_metric_group_extraction(self):
        """度量群組標籤正確提取。"""
        rule = {"alert": "TestAlert", "expr": "metric_a > 50",
                "labels": {"severity": "warning", "metric_group": "metric_a"}}
        assert extract_threshold_candidates(rule)["metric_group"] == "metric_a"


class TestAnalyzeRuleFiles:
    """分析告警規則檔案。"""

    def test_basic_rule_file(self, config_dir):
        """基本規則檔案分析。"""
        content = yaml.dump({
            "groups": [{
                "name": "test-alerts",
                "rules": [
                    {"alert": "HighCPU", "expr": "cpu > 80", "labels": {"severity": "warning"}},
                    {"record": "tenant:cpu:max", "expr": "max by(tenant) (cpu)"},
                ],
            }],
        })
        path = write_yaml(config_dir, "rules.yaml", content)
        candidates, recording, summary = analyze_rule_files([path])
        assert summary["alert_rules"] == 1
        assert summary["recording_rules"] == 1
        assert summary["total_groups"] == 1

    def test_empty_file(self, config_dir):
        """空規則檔案分析。"""
        path = write_yaml(config_dir, "empty.yaml", "")
        _, _, summary = analyze_rule_files([path])
        assert summary["total_rules"] == 0

    def test_nonexistent_file(self):
        """不存在的規則檔案報告錯誤。"""
        _, _, summary = analyze_rule_files(["/nonexistent/rules.yaml"])
        assert len(summary["errors"]) > 0

    def test_configmap_wrapped_rules(self, config_dir):
        """Rule files wrapped in ConfigMap format."""
        inner_dict = {
            "groups": [{
                "name": "test",
                "rules": [{"alert": "Test", "expr": "metric > 1",
                            "labels": {"severity": "warning"}}],
            }],
        }
        cm = {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "r"},
              "data": {"rules.yaml": yaml.dump(inner_dict)}}
        path = write_yaml(config_dir, "cm.yaml", yaml.dump(cm, default_flow_style=False))
        candidates, _, summary = analyze_rule_files([path])
        assert summary["alert_rules"] == 1


class TestAlertPatterns:
    """逐租戶複製的告警歸成幾種（`alert_patterns`）。"""

    @staticmethod
    def _analyze(config_dir, rules, label=DEFAULT_TENANT_LABEL, readers=None, **group):
        """*rules*：運算式，或規則的部分欄位（severity 預設 warning）。"""
        full = []
        for i, rule in enumerate(rules):
            rule = {"expr": rule} if isinstance(rule, str) else dict(rule)
            full.append({"alert": f"A{i}", "labels": {"severity": "warning"}, **rule})
        path = write_yaml(config_dir, "copies.yaml", yaml.dump(
            {"groups": [{"name": "g", "rules": full, **group}]}))
        candidates, _, summary = analyze_rule_files([path], label, readers or (lambda _m: {}))
        return [c["pattern"] for c in candidates], summary["alert_patterns"]

    def test_copies_that_differ_in_tenant_and_threshold_are_one(self, config_dir):
        cells, counts = self._analyze(config_dir, [
            'rate(x{job="db", tenant="t-1"}[5m]) > 80',
            '(rate(x{tenant="t-2",job="db"}[300s])) > 95.5',
            'rate(x{tenant=~"t-3",job="db"}[5m]) > 1e3'])
        assert cells == ["1", "2", "1"]  # the extra parentheses are not normalised
        assert (counts["naming_a_tenant"], counts["patterns"]) == (3, 2)
        assert counts["patterns_to_check_by_hand"] == 2

    @pytest.mark.parametrize("other", [
        'x{tenant="t-2"} < 80',                       # the other direction
        'x{tenant="t-2",queue="q"} > 80',             # another matcher
        'x{tenant="t-2"} offset 5m > 80',
        'y{tenant="t-2"} > 80',
        {"expr": 'x{tenant="t-2"} > 80', "for": "5m"},
        {"expr": 'x{tenant="t-2"} > 80', "keep_firing_for": "5m"},
        {"expr": 'x{tenant="t-2"} > 80', "labels": {"severity": "critical"}},
        {"expr": 'x{tenant="t-2"} > 80', "labels": {}},  # none is not "warning"
    ])
    def test_anything_else_that_differs_keeps_them_apart(self, config_dir, other):
        _, counts = self._analyze(config_dir, ['x{tenant="t-1"} > 80', other])
        assert (counts["naming_a_tenant"], counts["patterns"]) == (2, 2)

    @pytest.mark.parametrize("order", [(0, 1, 2), (1, 0, 2), (2, 1, 0), (0, 2, 1)])
    def test_a_rule_for_two_tenants_leaves_their_free_patterns_free(self, config_dir, order):
        rules = ['x{tenant="t-1"} > 80', 'x{tenant=~"t-1|t-2"} > 90', 'x{tenant="t-2"} > 100']
        _, counts = self._analyze(config_dir, [rules[i] for i in order])
        assert counts["patterns"] == 2

    def test_a_tenant_label_the_printer_quotes_is_one_too(self, config_dir):
        _, counts = self._analyze(config_dir, [
            'x{"tenant.id"="t-1"} > 80', 'x{"tenant.id"=~"t-2"} > 90'], label="tenant.id")
        assert (counts["naming_a_tenant"], counts["patterns"]) == (2, 1)

    def test_no_label_hint_while_a_rule_could_not_be_compared(self, config_dir):
        _, counts = self._analyze(config_dir, ['x > 1', 'sum(x{tenant=~"t-1|t-2"}) > 1'])
        assert counts["not_compared"] == 1
        assert not any("--tenant-label" in line for line in alert_pattern_lines(counts))

    def test_the_range_keeps_them_apart(self, config_dir):
        _, counts = self._analyze(config_dir, [
            'rate(x{tenant="t-1"}[5m]) > 1', 'rate(x{tenant="t-2"}[1h]) > 1'])
        assert counts["patterns"] == 2

    def test_a_state_compared_with_is_not_a_threshold(self, config_dir):
        _, counts = self._analyze(config_dir, [
            'x{tenant="t-1"} == 1', 'x{tenant="t-2"} == 1', 'x{tenant="t-3"} == 2'])
        assert (counts["naming_a_tenant"], counts["patterns"]) == (3, 2)

    def test_one_tenant_with_two_of_a_kind_needs_two(self, config_dir):
        cells, counts = self._analyze(config_dir, [
            'x{tenant="t-1"} > 80', 'x{tenant="t-1"} > 90', 'x{tenant="t-2"} > 70'])
        assert cells == ["1", "2", "1"]
        assert counts["patterns"] == 2

    @pytest.mark.parametrize("expr", [
        "x > 80", 'x{tenant!="t-1"} > 80', 'x{tenant=~"t-.*"} > 80', 'x{tenant=""} > 80',
        'x{note="tenant=\\"t-1\\""} > 80'])
    def test_a_rule_that_names_no_tenant_is_counted_apart(self, config_dir, expr):
        cells, counts = self._analyze(config_dir, [expr])
        assert cells == ["no-tenant"]
        assert (counts["naming_a_tenant"], counts["patterns"], counts["naming_no_tenant"]) == (0, 0, 1)

    @pytest.mark.parametrize("expr", [
        'x{tenant="t-1"} / x{tenant="t-2"} > 5',           # two tenants
        'x{tenant="t-1"} / x{tenant!="t-1"} > 5',
        'sum(x{tenant=~"t-1|t-2"}) > 100',                 # their total
        'topk(1, x{tenant=~"t-1|t-2"}) > 100'])
    def test_a_rule_that_cannot_be_compared_is_counted_apart(self, config_dir, expr):
        cells, counts = self._analyze(config_dir, [expr])
        assert cells == ["not-compared"]
        assert (counts["naming_a_tenant"], counts["patterns"], counts["not_compared"]) == (0, 0, 1)

    def test_a_rule_without_one_threshold_is_compared_as_it_stands(self, config_dir):
        cells, _ = self._analyze(config_dir, [
            f'x{{tenant="{t}"}} > {n} or y{{tenant="{t}"}} > 2'
            for t, n in (("t-1", 1), ("t-2", 1), ("t-3", 9))])
        assert cells == ["1", "1", "2"]

    def test_a_list_of_tenants_without_an_aggregation_is_compared(self, config_dir):
        _, counts = self._analyze(config_dir, [
            'x{tenant=~"t-1|t-2"} > 80', 'x{tenant="t-3"} > 90', 'x{tenant="t-2"} > 95'])
        assert (counts["naming_a_tenant"], counts["patterns"]) == (3, 2)  # t-2 has two

    def test_the_tenant_label_is_the_one_given(self, config_dir):
        rules = ['x{ns="t-1"} > 80', 'x{ns="t-2"} > 90']
        assert self._analyze(config_dir, rules)[1]["naming_no_tenant"] == 2
        assert self._analyze(config_dir, rules, label="ns")[1]["patterns"] == 1

    def test_group_labels_are_the_rules_labels(self, config_dir):
        path = write_yaml(config_dir, "g.yaml", yaml.dump({"groups": [{
            "name": "g", "labels": {"severity": "critical"}, "rules": [
                {"alert": "A", "expr": "x > 1"},
                {"alert": "B", "expr": "x > 1", "labels": {"severity": "info"}}]}]}))
        candidates, _, _ = analyze_rule_files([path], readers=lambda _m: {})
        assert [c["severity"] for c in candidates] == ["critical", "info"]

    def test_other_labels_that_differ_are_named(self, config_dir):
        _, counts = self._analyze(config_dir, [
            {"expr": f'x{{tenant="{t}"}} > 80',
             "labels": {"severity": "warning", "tenant": t, "team": "dba", "priority": p}}
            for t, p in (("t-1", "P1"), ("t-2", "P3"))])
        assert counts["patterns"] == 1
        assert counts["patterns_by_differing_label"] == {"priority": 1}

    def test_the_platform_lookup_keeps_unknown_apart_from_none(self, config_dir):
        rules = ['x{tenant="t-1"} > 80', 'y{tenant="t-1"} > 80']
        _, counts = self._analyze(config_dir, rules,
                                  readers=lambda m: {"P": ("k",)} if m == "x" else {})
        assert counts["patterns_on_a_platform_alert_metric"] == 1
        assert "1 read a metric" in alert_pattern_lines(counts)[1]
        _, counts = self._analyze(config_dir, rules, readers=lambda _m: None)
        assert counts["patterns_platform_unknown"] == 2
        assert "unknown" in alert_pattern_lines(counts)[1]

    def test_the_summary_never_gives_the_reduction_alone(self, config_dir):
        _, counts = self._analyze(config_dir, [
            'x{tenant="t-1"} > 80', 'x{tenant="t-2"} > 90', "x > 1", 'sum(x{tenant=~"t-1|t-2"}) > 1'])
        assert alert_pattern_lines(counts)[0] == (
            "Per-tenant copies: 2 alert rule(s) name a tenant and follow 1 distinct pattern(s); "
            "1 name no tenant; 1 could not be compared")

    def test_without_a_named_tenant_the_summary_points_at_the_label(self, config_dir):
        _, counts = self._analyze(config_dir, ["x > 1"])
        assert "--tenant-label" in alert_pattern_lines(counts)[1]


class TestBuildOnboardHintsDbTypes:
    """onboard-hints.json 的 db_types 由 Phase 2 規則的 metric 前綴推得（issue 1381）。"""

    @staticmethod
    def _hints(config_dir, exprs, tenants=("tenant-x", "tenant-y")):
        rules = [{"alert": f"A{i}", "expr": e, "labels": {"severity": "warning"}}
                 for i, e in enumerate(exprs)]
        path = write_yaml(config_dir, "rules.yaml",
                          yaml.dump({"groups": [{"name": "g", "rules": rules}]}))
        phase1 = ({t: {"receiver": {"type": "webhook"}} for t in tenants}, None)
        return _build_onboard_hints(phase1, analyze_rule_files([path]), None)

    def test_db_types_come_from_the_rule_metrics(self, config_dir):
        """真實 Phase 2 輸出（鍵是 metric_key）要能推出 DB 類型，不能永遠是空的。"""
        hints = self._hints(config_dir, [
            "mysql_global_status_threads_connected > 100",
            "sum(rate(redis_commands_processed_total[5m])) > 1000",
        ])
        assert hints["db_types"] == {"tenant-x": ["mariadb", "redis"],
                                     "tenant-y": ["mariadb", "redis"]}

    def test_prefix_not_substring(self, config_dir):
        """`es_` 只比對開頭；node_bytes_total 不是 Elasticsearch。"""
        hints = self._hints(config_dir, ["node_network_receive_bytes_total > 1e9"])
        assert hints["db_types"] == {}

    def test_the_kind_comes_from_the_registry_namespaces(self, config_dir):
        """#4270: ClickHouse's metrics are CamelCase (the hand map had
        `clickhouse_`); kube_* is the platform's, not an exporter kind."""
        hints = self._hints(config_dir, ["ClickHouseMetrics_TCPConnection > 100",
                                         "kube_pod_info > 0"])
        assert hints["db_types"] == {"tenant-x": ["clickhouse"],
                                     "tenant-y": ["clickhouse"]}

    def test_unparseable_rule_is_skipped(self, config_dir):
        """metric_key 為 None 的規則不影響其他規則的推斷。"""
        hints = self._hints(config_dir, ["pg_up == 0", "vector(1)"])
        assert hints["db_types"] == {"tenant-x": ["postgresql"],
                                     "tenant-y": ["postgresql"]}


class TestGenerateDefaultsFromCandidates:
    """從候選值產生預設值。"""

    def test_basic_defaults(self):
        """基本預設值產生 —— warning 進 defaults、critical 進另一層（#1218）。

        ⛔ 這支測試原本斷言 `defaults["defaults"]["cpu_critical"] == "95"`，
        也就是把缺陷本身釘成契約。`resolveCriticalRows` 只迭代租戶覆寫，所以
        `defaults:` 裡的 `<base>_critical` 產不出 critical 閾值——它會落到 base
        resolver，發出一條 `severity="warning"` 的 series，而 `_critical` 這串字會落進
        component/metric label 裡、不會變成 severity（`parseMetricKey` 切第一個底線：
        本例 `cpu_critical` → `{component="cpu", metric="critical"}`；無底線的 key →
        `component="default"`）。⛔ **不是** `metric="<整個 key>"`——後者正是 #731 的形狀，
        `app/rulepack_contract_test.go` 就是為了擋它而存在。
        沒有記錄規則 join 它，對應的 `tenant:alert_threshold:` 恆空、`*Critical` 恆不開火。
        兩個方向實測於 pkg/config/critical_tier_placement_test.go。而這支工具產出的
        檔案，標頭明寫「Review and merge into conf.d/_defaults.yaml」——照做的客戶
        會在合併當下失去整個 critical 分級，而那正是他們跑 onboard 的理由。
        """
        candidates = [
            {"status": "perfect", "metric_key": "cpu", "severity": "warning", "threshold_value": "80"},
            {"status": "perfect", "metric_key": "cpu", "severity": "critical", "threshold_value": "95"},
        ]
        defaults = generate_defaults_from_candidates(candidates)
        assert "defaults" in defaults
        assert defaults["defaults"]["cpu"] == "80"
        assert "cpu_critical" not in defaults["defaults"]
        assert defaults["critical_overrides"]["cpu_critical"] == "95"

    def test_critical_tier_is_rendered_as_a_commented_tenant_block(self):
        """產出檔裡 critical 層必須是註解、且指向租戶檔。

        parse 後的 `defaults:` 不得含它（否則照標頭指示合併就會複製缺陷），但值
        必須留在檔案裡——這支工具的全部價值就是把客戶既有的 critical 閾值撈出來。
        """
        candidates = [
            {"status": "perfect", "metric_key": "cpu", "severity": "warning", "threshold_value": "80"},
            {"status": "perfect", "metric_key": "cpu", "severity": "critical", "threshold_value": "95"},
        ]
        suggestion = generate_defaults_from_candidates(candidates)
        body = yaml.dump({"defaults": suggestion["defaults"]}) + \
            _render_critical_suggestion(suggestion["critical_overrides"],
                                        suggestion["defaults"])

        parsed = yaml.safe_load(body)
        assert parsed["defaults"] == {"cpu": "80"}
        assert not [k for k in parsed["defaults"] if k.endswith("_critical")]
        assert 'cpu_critical: "95"' in body
        assert "do NOT put these under `defaults:`" in body
        # 每一行 critical 建議都必須是註解——少一個 `#` 就等於把它併回 defaults:
        for line in body.splitlines():
            if "cpu_critical" in line:
                assert line.lstrip().startswith("#"), line

    # 兩個段落標題。取自渲染器本身而非再抄一次字面值：抄一次就是第二份契約，
    # 而這整個 PR 的主題就是手抄副本會各自漂移。
    _READY_HEADER = "# READY —"
    _BLOCKED_HEADER = "# ⛔ BLOCKED —"

    def test_the_two_section_headers_are_what_the_renderer_emits(self):
        """上面兩個常數是本檔的比對錨點，所以先證明它們真的出現在渲染輸出裡——
        否則後面每一條 `in body` / `not in body` 都會變成恆真或恆假。"""
        both = _render_critical_suggestion({"a_b_critical": "1", "c_d_critical": "2"},
                                           {"a_b": "1"})
        assert self._READY_HEADER in both, both
        assert self._BLOCKED_HEADER in both, both

    def test_dangling_critical_is_separated_from_the_copyable_ones(self):
        """⛔ 建議行分兩組，判準是 base 在不在**同一份** `defaults:`（#1218 盲審）。

        單一組的版本對每一條都給同一句指示「Copy each line into the `tenants:`
        block」，而唯一的 caveat 講錯了後果——「takes effect while `<base>` has a
        value」讀起來是「那一列不生效」，實際是 `ValidateTenantKeys` 把懸空的
        `<base>_critical` 放進 **blocking** `Errors`、tenant-api 拒收**整份**租戶檔
        （#1227；`gitops` 的 `validateReplacingOver` 裡的 `keyErrs`）。只有 critical severity 規則
        的客戶（只 page 不 warn，很常見）會 100% 命中。
        """
        candidates = [
            {"status": "perfect", "metric_key": "cpu", "severity": "warning", "threshold_value": "80"},
            {"status": "perfect", "metric_key": "cpu", "severity": "critical", "threshold_value": "95"},
            # base 從未以 warning severity 出現 → defaults 裡不會有 disk_usage
            {"status": "perfect", "metric_key": "disk_usage", "severity": "critical", "threshold_value": "95"},
        ]
        suggestion = generate_defaults_from_candidates(candidates)
        assert suggestion["defaults"] == {"cpu": "80"}
        assert set(suggestion["critical_overrides"]) == {
            "cpu_critical", "disk_usage_critical"}

        body = _render_critical_suggestion(
            suggestion["critical_overrides"], suggestion["defaults"])
        # 段落標題，不是「出現過這個字」——BLOCKED 段的說明文字本身就提到 READY
        # 清單（「move the line up to the READY list」），用鬆散比對會自己騙自己。
        assert body.count(self._READY_HEADER) == 1 and body.count(self._BLOCKED_HEADER) == 1
        ready, blocked = body.split(self._BLOCKED_HEADER, 1)

        # 有 base 的那條在 READY 段；沒有 base 的在 BLOCKED 段——不是交換
        assert "cpu_critical" in ready and "cpu_critical" not in blocked
        assert "disk_usage_critical" in blocked and "disk_usage_critical" not in ready
        # BLOCKED 段必須講對後果（整份被拒），不是「不生效」
        assert "WHOLE tenant file" in blocked
        # 數字仍然留著——這支工具的全部價值就是把客戶既有的閾值撈出來
        assert 'disk_usage_critical: "95"' in body
        # 兩組都必須整行是註解
        for line in body.splitlines():
            if "_critical:" in line:
                assert line.lstrip().startswith("#"), line

    def test_ready_states_which_defaults_it_was_judged_against(self):
        """⛔ READY 是拿**這份建議自己的** `defaults:` 算的，不是客戶部署中的
        `conf.d/_defaults.yaml`——這支工具從未讀過那個檔。而同一份產出的標頭寫
        「Review and merge into conf.d/_defaults.yaml」，review 這個動詞本身就在
        邀請選擇性合併：只要客戶決定不併某個 `<base>`，對應的 READY 行就變成
        BLOCKED 情境（整份租戶檔被拒），而檔案裡沒有任何字提醒他（round-2 盲審）。
        """
        # ⛔ fixture 必須同時產出 READY 與 BLOCKED 兩段，否則 `split(BLOCKED)[0]`
        # 就等於整份 body，這條斷言會退化成「檔案裡某處有這些字」——盲審實測前一版
        # 的 fixture 全部落在 READY、`split(...)[0] == body`，分段是裝飾性的。
        suggestion = generate_defaults_from_candidates([
            {"status": "perfect", "metric_key": "cpu", "severity": "warning", "threshold_value": "80"},
            {"status": "perfect", "metric_key": "cpu", "severity": "critical", "threshold_value": "95"},
            {"status": "perfect", "metric_key": "disk_usage", "severity": "critical", "threshold_value": "95"},
        ])
        body = _render_critical_suggestion(
            suggestion["critical_overrides"], suggestion["defaults"])
        assert self._BLOCKED_HEADER in body, body
        ready = body.split(self._BLOCKED_HEADER)[0]
        assert ready != body, "split 沒切到東西 ⇒ 下面的斷言退化成整檔搜尋"

        # 條件必須明講是「上面那個 defaults: 區塊」而且未查過部署中的檔，
        # 而且要在 READY 段**之內**——下界是 READY 標題，不是檔案開頭。
        # ⛔ 只驗「在 BLOCKED 之前」擋不住「被搬進共用前言」：前言也在 BLOCKED
        # 之前。變異實測：把條件搬到前言，只驗上界的版本照樣綠。
        lo = body.index(self._READY_HEADER)
        hi = body.index(self._BLOCKED_HEADER)
        for phrase in ("ABOVE", "never looked at your",
                       "once you have actually merged"):
            assert phrase in ready, (phrase, body)
            assert lo < body.index(phrase) < hi, (phrase, body)

        # ⛔ 而且必須**指名目的地檔案**。這一段的全部價值就是「別放進
        # _defaults.yaml」，但在 round-6 盲審之前，這份產出檔唯一出現過的檔名
        # 就是 conf.d/_defaults.yaml（它自己的檔頭指令），也就是這些 key 放進去
        # 會失效的那一個。變異實測：把這行拿掉，當時沒有任何測試轉紅。
        assert "conf.d/<tenant>.yaml" in ready, body
        assert "NOT" in ready and "conf.d/_defaults.yaml" in ready, body

    def test_blocked_remedy_states_its_fleet_wide_cost(self):
        """⛔ BLOCKED 的補救（把 `<base>` 加進 `defaults:`）不是免費的：實測一個
        `defaults:` key 在 3 租戶機隊上會讓**每一個**租戶多一條 warning 列，而同一
        個產品的 `_defaults.yaml` 標頭正好反過來警告不要這樣做（"Do NOT move one
        into `defaults:` to 'fix' the silence — that arms a platform-chosen
        number for every tenant"）。兩份產出檔給相反的建議是最糟的形狀。
        """
        suggestion = generate_defaults_from_candidates([
            {"status": "perfect", "metric_key": "disk_usage",
             "severity": "critical", "threshold_value": "95"},
        ])
        blocked = _render_critical_suggestion(
            suggestion["critical_overrides"], suggestion.get("defaults") or {})
        assert "EVERY" in blocked and "tenant" in blocked, blocked
        # 並且要說明沒有租戶範圍的替代路徑（base 寫成租戶 override 不算數）
        assert "resolveCriticalRows" in blocked, blocked
        assert "tenant override does not enable" in blocked, blocked

    def test_a_key_without_the_suffix_is_dropped_rather_than_mis_sliced(self):
        """⛔ 這支守衛（`onboard_platform.py` 的 `endswith(CRITICAL_SUFFIX)`）是為了
        修「類別」而加的——但加完**沒有任何斷言在守它**（round-4 盲審：刪掉那兩行，
        全檔照樣綠，因為六個呼叫點餵的都是 `*_critical`）。

        處置為何是丟棄而非保留：這一層收到的非 `_critical` key **不是客戶的數字**
        （客戶的閾值在 `defaults` 那一半，由 `:644` 依 severity 分流），而是產生器
        自己壞掉才會出現的東西。同檔「不要靜默丟棄客戶數字」的原則講的是**值**，
        不是畸形的鍵名——把它切掉九個字元再拿去比對 `defaults`，才會產生一個
        與這個 key 無關的判斷。
        """
        body = _render_critical_suggestion(
            {"cpu_critical": "95", "not_a_critical_key": "1"}, {"cpu": "80"})
        assert 'cpu_critical: "95"' in body
        assert "not_a_critical_key" not in body, body
        # …且不得把它誤切成 `not_a_criti` 之類的東西拿去比對
        assert "not_a_criti" not in body, body

    def test_all_blocked_when_the_estate_is_critical_only(self):
        """只 page 不 warn 的 estate：每一條建議都是懸空的，檔案不得出現 READY 段。"""
        suggestion = generate_defaults_from_candidates([
            {"status": "perfect", "metric_key": "disk_usage",
             "severity": "critical", "threshold_value": "95"},
        ])
        assert "defaults" not in suggestion
        body = _render_critical_suggestion(
            suggestion["critical_overrides"], suggestion.get("defaults") or {})
        assert self._BLOCKED_HEADER in body
        assert self._READY_HEADER not in body

    def test_critical_only_estate_never_writes_an_empty_defaults_mapping(self):
        """⛔ 空的 `defaults:` 必須**省略**，不能 dump 成 `defaults: {}`（#1218 盲審）。

        寫檔的守衛從 `if defaults:` 放寬成 `if suggestion:`，所以只有 critical
        severity 的 estate 現在會走到寫檔。而這個檔的標頭寫的是「Review and merge
        into conf.d/_defaults.yaml」——把一個字面的 `defaults: {}` 併到已經有內容的
        `_defaults.yaml` 上，等於清空平台整個 base tier；同一個編輯在「鍵不存在」時
        則無害。

        走真的 `_write_phase2_outputs`，不是重寫一次它的組字串邏輯。
        """
        from pathlib import Path

        import onboard_platform as op

        candidates = [
            {"status": "perfect", "metric_key": "disk_usage",
             "severity": "critical", "threshold_value": "95"},
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            report = {"files_written": [], "phases": {}}
            op._write_phase2_outputs(tmpdir, (candidates, [], {}), report)

            written = [p for p in report["files_written"]
                       if p.endswith(f"{op._CONFD_DIR}/_defaults.yaml")]
            assert written, report["files_written"]
            text = Path(written[0]).read_text(encoding="utf-8")

        parsed = yaml.safe_load(text)
        # 沒有 warning 層可建議時，`defaults:` 這個鍵根本不該存在
        assert parsed is None or "defaults" not in parsed, text
        assert "defaults: {}" not in text, text
        # …但撈回來的數字仍然在檔案裡，那是跑 onboard 的唯一理由
        assert 'disk_usage_critical: "95"' in text, text

    def test_no_critical_block_when_there_is_no_critical_tier(self):
        """空的一層不出標題——避免指向一個沒有內容的區段。"""
        candidates = [
            {"status": "perfect", "metric_key": "cpu", "severity": "warning", "threshold_value": "80"},
        ]
        suggestion = generate_defaults_from_candidates(candidates)
        assert "critical_overrides" not in suggestion
        assert _render_critical_suggestion(suggestion.get("critical_overrides", {})) == ""

    def test_the_customer_facing_text_never_spells_the_731_shape(self):
        """⛔ 這一支守的是「客戶會讀到的字」，不是 gate 的字。

        `check_threshold_reachability` 那邊已有一支守衛在防 #731 的 metric-label
        拼法，但它只看 gate 自己吐的訊息。這個檔案的文字有兩個出口，兩個都直接進
        客戶的視野：`_render_critical_suggestion` 寫進客戶 `_defaults.yaml` 的註解，
        以及本模組解釋 `_critical` 為何不能放 `defaults:` 的說明文字。

        ⛔ 實測（第五輪變異）：把這兩處改回 `metric="<整個 key>"`，`tests/ops/` 全綠
        ——修了措辭卻沒配斷言，這個 repo 第四次踩。`parseMetricKey` 切**第一個**底線，
        所以 `<base>_critical` 的 `_critical` 落在 component/metric label 裡而不會變成
        severity；把它寫成 `metric="<整個 key>"` 是在指一個不存在的 series。
        """
        import pathlib
        import re as _re

        import onboard_platform as _mod

        rendered = _render_critical_suggestion({"pg_connections_critical": "500"})
        assert rendered, "沒有輸出就沒有守到東西"

        source = pathlib.Path(_mod.__file__).read_text(encoding="utf-8")

        # ⛔ 兩個出口的規則不同，因為它們的讀者不同。第一版守衛在這裡犯過錯：
        # 用 `metric="[^"]*_critical[^"]*"` 去抓，只釘得住「label 裡含 _critical」
        # 這一種拼法，而變異寫成 `metric="<whole key>"` 就整個穿過去。釘拼法只會
        # 得到一份含那幾種拼法的 denylist。

        # 出口一：寫進客戶 `_defaults.yaml` 的註解。客戶檔不是教材，裡面的
        # `metric="…"` 一定是具體 label 值，出現佔位符就是把「切分」這件事糊掉。
        placeholder = _re.search(r'metric="[^"]*<[^"]*"', rendered)
        assert not placeholder, (
            f"寫進客戶檔的註解出現佔位符 {placeholder.group(0)!r}；"
            "客戶讀到的必須是具體 label 值"
        )

        # 而且註解給的對應必須自洽：`<key> -> {component="A", metric="B"}` 裡
        # `A_B` 必須就是 `<key>`。⛔ 這不是在 Python 重實作 parseMetricKey
        # （`rulepack_contract_test.go` 明文警告那會變成新的 echo chamber），
        # 是驗這個示例自己算得通——`metric="<whole key>"` 這類寫法算不通。
        example = _re.search(
            r'(\w+) -> \{component="([^"]*)", metric="([^"]*)"\}', rendered)
        assert example, f"註解不再給具體對應，讀者無從驗證：{rendered}"
        key, comp, met = example.groups()
        assert f"{comp}_{met}" == key, (
            f"註解裡的示例算不通：{key} 被說成 component={comp!r} metric={met!r}，"
            f"但 {comp}_{met} != {key}"
        )

        # 出口二：模組自己的說明文字。這裡**允許**寫出錯誤拼法，前提是明講它是
        # 錯的——樹上就有一句「Spelling it `metric="<whole key>"` names a series
        # that does not exist」。規則因此是「反例必須被標記為反例」，而不是
        # 「不准出現」。
        for i, line in enumerate(source.splitlines()):
            if not _re.search(r'metric="[^"]*<', line):
                continue
            window = " ".join(source.splitlines()[max(0, i - 1): i + 2])
            # ⛔ Explicit negations ONLY. The first version also accepted `⛔`
            # and `never`, which appear 8 and 7 times in this module — including
            # inside `_render_critical_suggestion`'s own docstring — so a future
            # placeholder passed as soon as it landed within one line of any
            # unrelated prose carrying either. The docstring claimed the rule was
            # "反例必須被標記為反例"; the marker set did not require a statement
            # that the spelling is WRONG. (CodeRabbit, PR #1410)
            # ⚠️ Honest limit: "is this marked as a counterexample" is a semantic
            # question, so this stays a denylist of negation phrasings. The hard,
            # derivable rule is the one above — the RENDERED output (what the
            # customer reads) may not contain a placeholder at all, and its
            # example must be arithmetically self-consistent.
            assert _re.search(r"does not exist|not a series|no such series", window), (
                f"第 {i + 1} 行寫出了 metric label 的佔位符拼法卻沒有標記為反例："
                f"{line.strip()!r} — 讀者會把它當成實際行為"
            )

        # 正面：註解必須點出「切第一個底線」，否則讀者無從判斷
        assert "first" in rendered.lower() or "第一個" in rendered, rendered

    def test_most_common_value(self):
        """最常見值作為預設值。"""
        candidates = [
            {"status": "perfect", "metric_key": "conn", "severity": "warning", "threshold_value": "100"},
            {"status": "perfect", "metric_key": "conn", "severity": "warning", "threshold_value": "100"},
            {"status": "perfect", "metric_key": "conn", "severity": "warning", "threshold_value": "200"},
        ]
        defaults = generate_defaults_from_candidates(candidates)
        assert defaults["defaults"]["conn"] == "100"

    def test_skip_unparseable(self):
        """跳過無法解析的候選值。"""
        candidates = [
            {"status": "unparseable", "metric_key": None, "severity": "warning", "threshold_value": None},
        ]
        assert generate_defaults_from_candidates(candidates) == {}


class TestWriteMigrationCsv:
    """產生遷移計畫 CSV 檔案。"""

    def test_csv_output(self, config_dir):
        """CSV 輸出正確產生。"""
        candidates = [{
            "alert_name": "HighCPU", "file": "rules.yaml", "group": "test",
            "status": "perfect", "severity": "warning", "metric_key": "cpu",
            "threshold_value": "80", "operator": ">", "aggregation": "max",
            "agg_reason": "test", "metric_group": None, "platform_alerts": {},
        }]
        path = os.path.join(config_dir, "plan.csv")
        write_migration_csv(candidates, path)
        assert os.path.exists(path)
        with open(path, encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        assert len(rows) == 1
        assert rows[0]["alert_name"] == "HighCPU"


class TestAWriteThatFailsExitsTwo:
    """#3107: the phase files are written by `_or_die` calls of
    the operator entry — a path that cannot be written ends the run at rc 2
    with the one line naming `-o/--output-dir`, at the call. No row of
    tests/shared/test_output_path_write_failure.py reaches the Phase 2 and
    Phase 3 calls (they are on its `UNREACHED_WRITER_CALLS`), so they are
    driven here.

    A specific break that reddens each: swap that call for the raising
    `write_operator_output` — the test then sees `OutputWriteError`, not
    `SystemExit`."""

    @staticmethod
    def _one_line(capsys, blocked):
        err = capsys.readouterr().err
        lines = [line for line in err.splitlines() if line.startswith("ERROR: ")]
        assert len(lines) == 1, err
        assert lines[0].startswith(f"ERROR: cannot write {blocked}: "), lines[0]
        assert lines[0].endswith("check the value given to -o/--output-dir"), lines[0]

    def test_the_migration_plan_csv(self, tmp_path, capsys):
        blocked = tmp_path / "migration-plan.csv"
        blocked.mkdir()
        with pytest.raises(SystemExit) as exc_info:
            write_migration_csv([], str(blocked))
        assert exc_info.value.code == 2
        self._one_line(capsys, blocked)

    def test_the_rule_checkup_csv(self, tmp_path, capsys):
        import onboard_platform as op
        blocked = tmp_path / "rule-checkup.csv"
        blocked.mkdir()
        with pytest.raises(SystemExit) as exc_info:
            op.write_checkup_csv({"kinds": [], "findings": []}, str(blocked))
        assert exc_info.value.code == 2
        self._one_line(capsys, blocked)

    def test_the_shared_rules_csv(self, tmp_path, capsys):
        import onboard_platform as op
        blocked = tmp_path / "shared-rules.csv"
        blocked.mkdir()
        with pytest.raises(SystemExit) as exc_info:
            op.write_shared_csv([], str(blocked))
        assert exc_info.value.code == 2
        self._one_line(capsys, blocked)

    def test_the_shared_rules(self, tmp_path, capsys, monkeypatch):
        import onboard_platform as op
        blocked = tmp_path / op._PHASE2_DIR / "shared-rules.yaml"
        blocked.mkdir(parents=True)
        monkeypatch.setattr(op._rule_share, "render", lambda _plan: "groups: []\n")
        plan = op._rule_share.Plan()
        plan.kinds = [object()]
        report = {"files_written": [], "phases": {}}
        with pytest.raises(SystemExit) as exc_info:
            op._write_phase2_outputs(str(tmp_path), ([], [], {"shared_rules": []}), report,
                                     confd=[], shared=plan)
        assert exc_info.value.code == 2
        self._one_line(capsys, blocked)

    def test_the_phase_1_summary(self, tmp_path, capsys):
        """A row does reach this call, but from the command line `main()`'s
        handler for the hints file would catch a raising form too: in
        process is where the call's own exit shows."""
        import onboard_platform as op
        blocked = tmp_path / "phase1-routing" / "routing-summary.csv"
        blocked.mkdir(parents=True)
        report = {"files_written": [], "phases": {}}
        with pytest.raises(SystemExit) as exc_info:
            op._write_phase1_outputs(str(tmp_path), ({}, {}), report, confd=[])
        assert exc_info.value.code == 2
        self._one_line(capsys, blocked)

    @pytest.mark.parametrize("name", ["mysql-relabel-suggestion.yaml", "scrape-analysis.yaml"])
    def test_a_phase_3_file(self, tmp_path, capsys, name):
        import onboard_platform as op
        blocked = tmp_path / op._ARTIFACT_DIR / name
        blocked.mkdir(parents=True)
        jobs = [{"job_name": "mysql", "has_tenant_mapping": False, "mapping_type": None,
                 "suggestions": [{"description": "add a tenant label",
                                  "snippet": {"relabel_configs": []}}]}]
        report = {"files_written": [], "phases": {}}
        with pytest.raises(SystemExit) as exc_info:
            op._write_phase3_outputs(str(tmp_path), (jobs, {"total_jobs": 1}), report)
        assert exc_info.value.code == 2
        self._one_line(capsys, blocked)

    def test_the_phase_3_files_are_0600(self, tmp_path):
        """#3107: no gate row reaches these two calls, so their mode is held
        here."""
        import onboard_platform as op
        jobs = [{"job_name": "mysql", "has_tenant_mapping": False, "mapping_type": None,
                 "suggestions": [{"description": "add a tenant label",
                                  "snippet": {"relabel_configs": []}}]}]
        report = {"files_written": [], "phases": {}}
        op._write_phase3_outputs(str(tmp_path), (jobs, {"total_jobs": 1}), report)
        written = sorted(os.path.basename(p) for p in report["files_written"])
        assert written == ["mysql-relabel-suggestion.yaml", "scrape-analysis.yaml"]
        if os.name == "posix":
            assert {os.stat(p).st_mode & 0o777 for p in report["files_written"]} == {0o600}


# ============================================================
# Phase 3: Scrape Config Analysis
# ============================================================

class TestParseScrapeConfigs:
    """解析 Prometheus 抓取設定。"""

    def test_raw_prometheus_yaml(self, config_dir):
        """Prometheus 原始 YAML 正確解析。"""
        path = write_yaml(config_dir, "prom.yaml", yaml.dump({
            "scrape_configs": [
                {"job_name": "node", "static_configs": [{"targets": ["localhost:9100"]}]},
            ],
        }))
        result = parse_scrape_configs(path)
        assert len(result) == 1
        assert result[0]["job_name"] == "node"

    def test_configmap_wrapped(self, config_dir):
        """ConfigMap 包裝的抓取設定正確解析。"""
        inner = yaml.dump({"scrape_configs": [{"job_name": "kubelet"}]})
        path = write_yaml(config_dir, "cm.yaml", yaml.dump({
            "apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "prom"},
            "data": {"prometheus.yml": inner},
        }))
        result = parse_scrape_configs(path)
        assert len(result) == 1

    def test_empty_file(self, config_dir):
        """空抓取設定檔案回傳空列表。"""
        path = write_yaml(config_dir, "empty.yaml", "")
        assert parse_scrape_configs(path) == []

    # #3206（ADR-203 §12）：prometheus.yml 以 Prometheus 自己的 config.Load 讀
    # （`da-read prometheus`）；讀不了就拋 PrometheusConfigError、點名原因，不回 []。

    def test_values_are_prometheus_reading_and_only_written_keys(self, config_dir):
        """relabel 的 action 照 Prometheus 轉小寫；Prometheus 補的預設值（regex、
        separator、scrape_timeout…）不出現；kubernetes_sd_configs 照讀。"""
        path = write_yaml(config_dir, "prom.yml", (
            "scrape_configs:\n- job_name: k\n  kubernetes_sd_configs: [{role: pod}]\n"
            "  relabel_configs:\n  - source_labels: [__meta_kubernetes_namespace]\n"
            "    target_label: tenant\n    action: Replace\n"))
        assert parse_scrape_configs(path) == [{
            "job_name": "k", "kubernetes_sd_configs": [{"role": "pod"}],
            "relabel_configs": [{"source_labels": ["__meta_kubernetes_namespace"],
                                 "target_label": "tenant", "action": "replace"}]}]

    def test_configmap_two_layers(self, config_dir):
        """外層以 Kubernetes 讀法取出字串，內層經 stdin 交給 Prometheus 的載入函式。"""
        path = write_yaml(config_dir, "cm.yaml", (
            "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: prom}\n"
            "data:\n  prometheus.yml: |\n"
            "    scrape_configs:\n    - job_name: a\n      static_configs: [{targets: [h]}]\n"))
        assert parse_scrape_configs(path) == [
            {"job_name": "a", "static_configs": [{"targets": ["h"]}]}]

    @pytest.mark.parametrize("text,reason", [
        ("scrape_configz: []\n", "field scrape_configz not found"),
        ("scrape_configs:\n- {job_name: a}\n- {job_name: a}\n", "found multiple scrape configs"),
        ("just a string\n", "cannot unmarshal"),
    ])
    def test_what_prometheus_refuses_is_refused(self, config_dir, text, reason):
        """#3206：以前照 PyYAML 讀、Prometheus 不收的設定也拿來分析；現在拒收並帶原因。"""
        path = write_yaml(config_dir, "prom.yml", text)
        with pytest.raises(PrometheusConfigError) as exc_info:
            parse_scrape_configs(path)
        assert exc_info.value.refused_by_reader
        assert "Prometheus' config loader cannot read" in str(exc_info.value)
        assert any(reason in ln for ln in exc_info.value.detail_lines), (
            exc_info.value.detail_lines)

    def test_configmap_without_the_key_is_refused(self, config_dir):
        path = write_yaml(config_dir, "cm.yaml", (
            "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: p}\ndata:\n  other.yml: 'x'\n"))
        with pytest.raises(PrometheusConfigError, match="no `data.prometheus.yml` key"):
            parse_scrape_configs(path)

    def test_missing_da_read_is_an_error(self, config_dir, monkeypatch, tmp_path):
        """找不到 da-read：拒收並說明怎麼取得，不退回自己解析。"""
        monkeypatch.delenv("DA_READ_BINARY", raising=False)
        monkeypatch.setenv("PATH", str(tmp_path))
        path = write_yaml(config_dir, "prom.yml", "scrape_configs: []\n")
        with pytest.raises(PrometheusConfigError, match="da-read was not found") as exc_info:
            parse_scrape_configs(path)
        assert not exc_info.value.refused_by_reader

    def test_main_missing_scrape_config_is_a_caller_error(self, config_dir, monkeypatch, capsys):
        """`--scrape-config` 指向不存在的檔：讀不到輸入是呼叫端錯誤，rc 2 並點名該檔
        （dev-rules §13）；以前是 rc 1（當成「沒有 scrape_configs」）。"""
        import onboard_platform as op
        missing = os.path.join(config_dir, "no-such-prometheus.yml")
        monkeypatch.setattr("sys.argv", ["onboard_platform.py", "--scrape-config", missing,
                                         "--dry-run"])
        # #3797: the declaration's refusal (rc 2 through `run()`), before any phase.
        from _lib_exitcodes import CallerError
        with pytest.raises(CallerError) as exc_info:
            op.main()
        assert str(exc_info.value) == f"--scrape-config {missing}: No such file or directory"

    def test_main_names_the_refusal(self, config_dir, monkeypatch, capsys):
        """main：Phase 3 的設定被拒收時 rc 2，stderr 帶 Prometheus 的原因。"""
        import onboard_platform as op
        path = write_yaml(config_dir, "prom.yml", "scrape_configz: []\n")
        monkeypatch.setattr("sys.argv", ["onboard_platform.py", "--scrape-config", path,
                                         "--dry-run"])
        with pytest.raises(SystemExit) as exc_info:
            op.main()
        assert exc_info.value.code == 2
        assert "field scrape_configz not found" in capsys.readouterr().err


class TestAnalyzeRelabelConfigs:
    """分析標籤重標記設定。"""

    def test_namespace_mapping(self):
        """命名空間租戶映射偵測。"""
        sc = {
            "job_name": "pod-monitor",
            "relabel_configs": [
                {"source_labels": ["__meta_kubernetes_namespace"], "target_label": "tenant"},
            ],
        }
        result = analyze_relabel_configs(sc)
        assert result["has_tenant_mapping"] is True
        assert result["mapping_type"] == "namespace"

    def test_service_label_mapping(self):
        """服務標籤租戶映射偵測。"""
        sc = {
            "job_name": "svc-monitor",
            "relabel_configs": [
                {"source_labels": ["__meta_kubernetes_service_label_tenant"],
                 "target_label": "tenant"},
            ],
        }
        result = analyze_relabel_configs(sc)
        assert result["has_tenant_mapping"] is True
        assert result["mapping_type"] == "service_label"

    def test_no_tenant_mapping(self):
        """無租戶映射時提供建議。"""
        sc = {
            "job_name": "basic",
            "relabel_configs": [
                {"source_labels": ["__address__"], "target_label": "__param_target"},
            ],
        }
        result = analyze_relabel_configs(sc)
        assert result["has_tenant_mapping"] is False
        assert len(result["suggestions"]) > 0

    def test_custom_tenant_label(self):
        """自訂租戶標籤名稱的映射偵測。"""
        sc = {
            "job_name": "custom",
            "relabel_configs": [
                {"source_labels": ["__meta_kubernetes_namespace"], "target_label": "cluster"},
            ],
        }
        assert analyze_relabel_configs(sc, tenant_label="cluster")["has_tenant_mapping"] is True

    def test_metric_relabel_configs(self):
        """度量重標記設定中的租戶映射偵測。"""
        sc = {
            "job_name": "exporter",
            "metric_relabel_configs": [
                {"source_labels": ["__meta_kubernetes_namespace"], "target_label": "tenant"},
            ],
        }
        assert analyze_relabel_configs(sc)["has_tenant_mapping"] is True


class TestAnalyzeScrapeConfigs:
    """分析所有抓取設定。"""

    def test_mixed_jobs(self):
        """混合有無租戶映射的工作分析。"""
        scrape_configs = [
            {"job_name": "with-tenant",
             "relabel_configs": [
                 {"source_labels": ["__meta_kubernetes_namespace"], "target_label": "tenant"},
             ]},
            {"job_name": "without-tenant", "relabel_configs": []},
        ]
        _, summary = analyze_scrape_configs(scrape_configs)
        assert summary["total_jobs"] == 2
        assert summary["with_tenant_mapping"] == 1
        assert summary["without_tenant_mapping"] == 1


# ============================================================
# Integration: Output Generation
# ============================================================

class TestScanRuleFiles:
    """掃描規則檔案。"""

    def test_paths_are_taken_as_given(self, config_dir):
        """目錄遞迴取 *.yaml／*.yml；檔案照給的讀；不展開 glob（#3463）。"""
        write_yaml(config_dir, "a.yaml", "groups: []")
        write_yaml(config_dir, "b.yml", "groups: []")
        write_yaml(config_dir, "c.txt", "not yaml")
        assert len(scan_rule_files([config_dir])) == 2
        assert scan_rule_files([os.path.join(config_dir, "c.txt")]) == [
            os.path.join(config_dir, "c.txt")]
        assert scan_rule_files([os.path.join(config_dir, "*.yaml")]) == []


class TestWriteOutputs:
    """產生輸出檔案與報告。"""

    def test_dry_run(self):
        """乾運行模式不產生實際檔案。"""
        report = write_outputs(
            "/tmp/test",
            phase1_results=({"db-a": {"receiver": {"type": "webhook"}}},
                            {"tenant_routes": 1, "total_routes": 1,
                             "skipped_routes": [], "dedup_tenants": {}, "warnings": []}),
            dry_run=True,
        )
        assert "phase1" in report["phases"]
        assert len(report["files_written"]) == 0

    def test_phase1_file_output(self, config_dir):
        """Phase 1 輸出檔案正確產生。"""
        report = write_outputs(
            config_dir,
            phase1_results=(
                {"db-a": {"receiver": {"type": "webhook", "url": "https://a.com"}}},
                {"tenant_routes": 1, "total_routes": 1, "skipped_routes": [],
                 "dedup_tenants": {}, "warnings": []},
            ),
        )
        assert len(report["files_written"]) > 0
        assert os.path.exists(os.path.join(config_dir, _CONFD_DIR, "db-a.yaml"))

    @pytest.mark.parametrize("by,cell", [
        ({"B": ("k2",), "A": ("k1", "k1_critical")}, "A(k1 k1_critical); B(k2)"),
        ({}, "none"),
        # the rule packs could not be read: not "none"
        (None, "unknown"),
    ], ids=["alerts", "none", "unknown"])
    def test_platform_alerts_cell(self, by, cell):
        assert platform_alerts_cell(by) == cell

    def test_an_unparseable_rule_is_not_looked_up(self):
        """Not parsed is not "no platform alert reads it": the cell is empty,
        never `none`, and the candidate carries no lookup."""
        rule = {"alert": "Weird", "expr": "vector(1)", "labels": {"severity": "warning"}}
        result = extract_threshold_candidates(rule, readers=lambda m: {})
        assert result["status"] == "unparseable" and "platform_alerts" not in result
        assert platform_alerts_cell() == ""

    def test_csv_writes_the_platform_alerts_cell(self, config_dir):
        candidates = [{"alert_name": "A", "metric_key": "m", "status": "perfect",
                       "platform_alerts": None}]
        path = os.path.join(config_dir, "plan.csv")
        write_migration_csv(candidates, path)
        with open(path, encoding="utf-8") as f:
            [row] = list(csv.DictReader(f))
        assert row["platform_alerts"] == "unknown" and "dict_match" not in row

    def test_phase2_file_output(self, config_dir):
        """Phase 2 輸出檔案正確產生。"""
        candidates = [
            {"alert_name": "Test", "file": "r.yaml", "group": "g",
             "status": "perfect", "severity": "warning", "metric_key": "cpu",
             "threshold_value": "80", "operator": ">", "aggregation": "max",
             "agg_reason": "test", "metric_group": None, "platform_alerts": {}},
        ]
        report = write_outputs(
            config_dir,
            phase2_results=(candidates, [],
                            {"files_scanned": 1, "total_groups": 1, "total_rules": 1,
                             "alert_rules": 1, "recording_rules": 0, "parseable": 1,
                             "unparseable": 0, "errors": []}),
        )
        assert os.path.exists(os.path.join(config_dir, "phase2-rules", "migration-plan.csv"))

    def test_no_results_empty_report(self):
        """無結果時產生空白報告。"""
        report = write_outputs("/tmp/test", dry_run=True)
        assert report["phases"] == {}


# ---------------------------------------------------------------------------
# ADR-202 (blind review F1): tenant ids taken from an Alertmanager config
# ---------------------------------------------------------------------------

class TestInvalidTenantIdFromAlertmanager:
    """Phase 1 turns each `tenant` matcher value into a conf.d key and a file
    name. `Team_A` used to be written as phase1-routing/Team_A.yaml (and into
    onboard-hints.json) at rc 0 — a conf.d generate-routes refuses in every
    mode. Now rc 2 and nothing written, in every output mode."""

    @staticmethod
    def _am(tmp_path, tenants):
        routes = [{"matchers": [f'tenant="{t}"'], "receiver": f"r-{i}"}
                  for i, t in enumerate(tenants)]
        receivers = [{"name": "default"}] + [
            {"name": f"r-{i}", "webhook_configs": [{"url": "https://hooks.example.com/x"}]}
            for i in range(len(tenants))]
        path = tmp_path / "am.yml"
        path.write_text(yaml.safe_dump(make_am_config(routes=routes, receivers=receivers)),
                        encoding="utf-8")
        return str(path)

    def _run(self, monkeypatch, argv):
        import onboard_platform as op
        monkeypatch.setattr("sys.argv", ["onboard_platform.py", *argv])
        with pytest.raises(SystemExit) as exc_info:
            op.main()
        return exc_info.value.code

    @pytest.mark.parametrize("extra", [[], ["--dry-run"], ["--json"]],
                             ids=["write", "dry-run", "json"])
    def test_refused_and_nothing_written(self, tmp_path, monkeypatch, capsys, extra):
        out = tmp_path / "out"
        rc = self._run(monkeypatch, ["--alertmanager-config",
                                     self._am(tmp_path, ["db-a", "Team_A"]),
                                     "-o", str(out), *extra])
        assert rc == 2
        assert not out.exists(), list(out.rglob("*"))
        err = capsys.readouterr().err
        assert "'Team_A'" in err and "DNS-1123" in err, err

    def test_valid_ids_still_written(self, tmp_path, monkeypatch):
        out = tmp_path / "out"
        rc = self._run(monkeypatch, ["--alertmanager-config",
                                     self._am(tmp_path, ["db-a"]), "-o", str(out)])
        assert rc == 0
        assert (out / _CONFD_DIR / "db-a.yaml").exists()

    def test_an_unwritable_hints_file_is_rc_2_and_one_line(self, tmp_path, monkeypatch, capsys):
        """#3107: `onboard-hints.json` is written by the library writer, which
        RAISES `OutputWriteError`; `main()`'s handler around `write_outputs`
        is what turns that into rc 2 and one line naming the flag (every
        other file here is written by an `_or_die` call, which exits on its
        own). The hints file is the last thing written, so a directory in
        its place is reached with everything before it done.

        A specific break that reddens this: remove that `except
        OutputWriteError` — the run then ends in a traceback."""
        out = tmp_path / "out"
        hints = out / "onboard-hints.json"
        hints.mkdir(parents=True)
        rc = self._run(monkeypatch, ["--alertmanager-config", self._am(tmp_path, ["t1"]),
                                     "-o", str(out)])
        assert rc == 2
        err = capsys.readouterr().err
        errors = [line for line in err.splitlines() if line.startswith("ERROR: ")]
        assert len(errors) == 1, err
        assert errors[0].startswith(f"ERROR: cannot write {hints}: "), errors[0]
        assert errors[0].endswith("check the value given to -o/--output-dir"), errors[0]
        assert "Traceback" not in err


class TestConfdThroughDaGuardWrite:
    """Phase 1／Phase 2 的 conf.d 檔一批交給 da-guard write（#3206 10c）。"""

    def test_a_write_stopped_part_way_names_the_files(self, tmp_path, capsys, monkeypatch):
        import _lib_confedit
        import onboard_platform as op

        def stopped(root, entries, **_kw):
            raise _lib_confedit.PartialWrite(
                ["tenant-a.yaml"], "_defaults.yaml",
                OSError("disk full"), maybe_written=["_defaults.yaml"])
        monkeypatch.setattr(_lib_confedit, "write_all", stopped)
        out = tmp_path / "out"
        with pytest.raises(SystemExit) as exc:
            op.write_outputs(str(out), phase1_results=(
                {"tenant-a": {"receiver": {"type": "webhook", "url": "https://h.example/a"}}},
                {"dedup_tenants": {}}))
        assert exc.value.code == 2
        err = capsys.readouterr().err
        assert "stopped part-way" in err and "tenant-a.yaml" in err \
            and "_defaults.yaml" in err and "not rolled back" in err, err
        # nothing after the batch (the CSV, the hints) is written
        assert not (out / "phase1-routing" / "routing-summary.csv").exists()

    def test_a_value_with_no_contract_type_is_exit_2_naming_it(self, tmp_path, capsys):
        import onboard_platform as op
        out = tmp_path / "out"
        with pytest.raises(SystemExit) as exc:
            op.write_outputs(str(out), phase1_results=(
                {"tenant-a": {"receiver": {"type": "webhook", "url": "https://h.example/a"},
                              "group_wait": float("inf")}},
                {"dedup_tenants": {}}))
        assert exc.value.code == 2
        err = capsys.readouterr().err
        assert f"{_CONFD_DIR}/tenant-a.yaml" in err and "group_wait" in err, err
        assert not out.exists() or not any(out.rglob("*"))



def test_read_rule_files_names_a_manifest_without_kind(tmp_path):
    """#3426 round 3: a file with an `apiVersion` but no `kind` sets out to
    be a Kubernetes object; kubectl's reason is the error, not "No 'groups'
    found" (it used to be taken for other YAML)."""
    from onboard_platform import _read_rule_files
    p = tmp_path / "cm.yaml"
    p.write_text("apiVersion: v1\nmetadata: {name: c}\ndata: {r.yml: 'groups: []'}\n",
                 encoding="utf-8")
    ((path, groups, error),) = _read_rule_files([str(p)])
    assert path == str(p) and groups is None
    assert "it has no `kind`" in error and "No 'groups'" not in error, error


_ONBOARD_RULES = ("groups:\n- name: g\n  rules:\n"
                  "  - {alert: HighConn, expr: 'mysql_connections > 80',"
                  " labels: {severity: warning}}\n")


def _onboard_rules(monkeypatch, argv):
    import onboard_platform as op
    from _lib_exitcodes import CallerError, exit_on_crash
    monkeypatch.setattr("sys.argv", ["onboard_platform.py", "--dry-run", *argv])
    with pytest.raises(SystemExit) as exc_info:
        try:
            op.main()
        except CallerError as exc:  # #3901: a declared input refused — as run() ends it
            exit_on_crash(exc)
    return exc_info.value.code


def test_rule_files_dir_with_a_chart_is_named_until_excluded(tmp_path, monkeypatch, capsys):
    """#3426: `--rule-files <dir>` walks *.yaml / *.yml; a Chart.yaml there is
    no rule file and no manifest — named with the `--exclude` hint, rc 2;
    `--exclude Chart.yaml` leaves it out and the run passes."""
    rules = tmp_path / "rules"
    (rules / "helm").mkdir(parents=True)
    (rules / "a.yaml").write_text(_ONBOARD_RULES, encoding="utf-8")
    (rules / "helm" / "Chart.yaml").write_text("apiVersion: v2\nname: c\nversion: 0.1.0\n",
                                               encoding="utf-8")
    argv = ["--rule-files", str(rules), "-o", str(tmp_path / "out")]
    assert _onboard_rules(monkeypatch, argv) == 2
    err = capsys.readouterr().err
    assert "Chart.yaml" in err and "--exclude" in err and "it has no `kind`" in err, err
    assert _onboard_rules(monkeypatch, [*argv, "--exclude", "Chart.yaml"]) == 0
    err = capsys.readouterr().err
    assert "Scanned 1 file(s), 1 rule(s)" in err, err


def test_rule_files_reads_a_prometheusrule(tmp_path):
    """#3426 F11: a PrometheusRule's `spec` is read (ConfigMaps only, before)."""
    from onboard_platform import _read_rule_files
    p = tmp_path / "pr.yaml"
    p.write_text("apiVersion: monitoring.coreos.com/v1\nkind: PrometheusRule\n"
                 "metadata: {name: p}\nspec:\n" + "".join(
                     f"  {ln}\n" for ln in _ONBOARD_RULES.splitlines()), encoding="utf-8")
    ((path, groups, error),) = _read_rule_files([str(p)])
    assert error is None and groups[0]["rules"][0]["alert"] == "HighConn"


def test_rule_files_exclude_that_leaves_nothing_exits_2(tmp_path, monkeypatch, capsys):
    """#3426 F16: an --exclude that leaves none of the files found is rc 2,
    saying so — it used to be "No rule files found" and rc 1."""
    rules = tmp_path / "rules"
    rules.mkdir()
    (rules / "a.yaml").write_text(_ONBOARD_RULES, encoding="utf-8")
    argv = ["--rule-files", str(rules), "-o", str(tmp_path / "out"), "--exclude", "*.yaml"]
    assert _onboard_rules(monkeypatch, argv) == 2
    assert "every one excluded" in capsys.readouterr().err


@pytest.mark.parametrize("kind", ["empty", "dangling"])
def test_rule_files_empty_file_or_dangling_symlink_exits_2(tmp_path, monkeypatch, capsys, kind):
    """#3426 F14 / F15: named, rc 2."""
    rules = tmp_path / "rules"
    rules.mkdir()
    (rules / "a.yaml").write_text(_ONBOARD_RULES, encoding="utf-8")
    if kind == "empty":
        (rules / "b.yaml").write_text("---\n", encoding="utf-8")
    else:
        symlink_or_skip(str(rules / "gone.yaml"), str(rules / "b.yaml"))
    assert _onboard_rules(monkeypatch, ["--rule-files", str(rules),
                                        "-o", str(tmp_path / "out")]) == 2
    assert "b.yaml" in capsys.readouterr().err


def test_rule_files_exclude_matches_a_given_file_by_its_path_as_given(tmp_path, monkeypatch,
                                                                      capsys):
    """#3426 F16: for a file given as a target (the shell expanded the
    pattern), a pattern with `/` is matched against the path as given —
    `'*/recipes/*'`, as cli-reference says; relative to a directory given,
    `'recipes/*'`."""
    rules = tmp_path / "rules"
    (rules / "recipes").mkdir(parents=True)
    (rules / "a.yaml").write_text(_ONBOARD_RULES, encoding="utf-8")
    (rules / "recipes" / "r.yaml").write_text("recipe: x\n", encoding="utf-8")
    given = [str(rules / "a.yaml"), str(rules / "recipes" / "r.yaml")]
    assert _onboard_rules(monkeypatch, ["--rule-files", *given, "-o", str(tmp_path / "o1"),
                                        "--exclude", "*/recipes/*"]) == 0
    assert _onboard_rules(monkeypatch, ["--rule-files", *given, "-o", str(tmp_path / "o2"),
                                        "--exclude", "recipes/*"]) == 2
    assert _onboard_rules(monkeypatch, ["--rule-files", str(rules), "-o", str(tmp_path / "o3"),
                                        "--exclude", "recipes/*"]) == 0


def test_rule_files_a_given_dangling_symlink_among_others_exits_2(tmp_path, monkeypatch,
                                                                   capsys):
    """#3426: a dangling symlink among the targets (the shell expands a
    pattern to it) is named, rc 2 — never passed over."""
    rules = tmp_path / "rules"
    rules.mkdir()
    (rules / "a.yaml").write_text(_ONBOARD_RULES, encoding="utf-8")
    symlink_or_skip(str(rules / "gone.yaml"), str(rules / "b.yaml"))
    assert _onboard_rules(monkeypatch, ["--rule-files", str(rules / "a.yaml"),
                                        str(rules / "b.yaml"),
                                        "-o", str(tmp_path / "out")]) == 2
    err = capsys.readouterr().err
    assert "b.yaml" in err and "dangling symlink" in err


def test_rule_files_a_path_with_a_bracket_is_that_file(tmp_path, monkeypatch, capsys):
    """#3463: `rules/b[1].yaml` that is there is read — it was taken for the
    glob `b[1].yaml`, which matches `b1.yaml` and not the file itself, so
    the run read the wrong file (or none: `selects no file`, rc 2)."""
    rules = tmp_path / "rules"
    rules.mkdir()
    (rules / "b[1].yaml").write_text(_ONBOARD_RULES, encoding="utf-8")
    # What the glob would pick instead: no rule file, so reading it is rc 2.
    (rules / "b1.yaml").write_text("apiVersion: v2\nname: decoy\n", encoding="utf-8")
    assert _onboard_rules(monkeypatch, ["--rule-files", str(rules / "b[1].yaml"),
                                        "-o", str(tmp_path / "out")]) == 0
    err = capsys.readouterr().err
    assert "Scanned 1 file(s), 1 rule(s)" in err and "b1.yaml" not in err, err


def test_rule_files_takes_several_paths(tmp_path, monkeypatch, capsys):
    """#3463: `--rule-files` takes paths (`nargs='+'`), as `lint` does — what
    an unquoted pattern expands to was `unrecognized arguments`, rc 2."""
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "a.yaml").write_text(_ONBOARD_RULES, encoding="utf-8")
    (tmp_path / "b.yml").write_text(_ONBOARD_RULES, encoding="utf-8")
    assert _onboard_rules(monkeypatch, ["--rule-files", str(tmp_path / "d"),
                                        str(tmp_path / "b.yml"),
                                        "-o", str(tmp_path / "out")]) == 0
    assert "Scanned 2 file(s), 2 rule(s)" in capsys.readouterr().err


def test_rule_files_a_quoted_pattern_is_a_path_that_is_not_there(tmp_path, monkeypatch, capsys):
    """#3463 (breaking): a pattern the shell did not expand (`'x/*.yaml'`,
    or a Kubernetes Job's `args`) is a path, and nothing is there — rc 2,
    named; it was expanded and read (rc 0)."""
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "a.yaml").write_text(_ONBOARD_RULES, encoding="utf-8")
    pattern = str(tmp_path / "x" / "*.yaml")
    assert _onboard_rules(monkeypatch, ["--rule-files", pattern, "-o", str(tmp_path / "out")]) == 2
    assert capsys.readouterr().err == f"ERROR: --rule-files {pattern}: No such file or directory\n"
    assert not (tmp_path / "out").exists()


def test_rule_files_given_twice_adds_up(tmp_path, monkeypatch, capsys):
    """#3463: a repeated `--rule-files` adds its values (`action="extend"`),
    as the repeatable `--exclude` beside it does — with the default
    `store`, the last one won and the earlier paths were not read, without
    a word."""
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "a.yaml").write_text(_ONBOARD_RULES, encoding="utf-8")
    (tmp_path / "b.yml").write_text(_ONBOARD_RULES, encoding="utf-8")
    assert _onboard_rules(monkeypatch, ["--rule-files", str(tmp_path / "b.yml"),
                                        "--rule-files", str(tmp_path / "d"),
                                        "-o", str(tmp_path / "out")]) == 0
    assert "Scanned 2 file(s), 2 rule(s)" in capsys.readouterr().err


# ============================================================
# #4097: Phase 3 says whether the Prometheus config names its cluster
# (`global.external_labels.da_cluster`, ADR-401 §Contract items 1 and 7)
# ============================================================

_JOB = "scrape_configs:\n- job_name: a\n  static_configs: [{targets: [h]}]\n"
_IDENTITY_UNSET = ("external_labels.da_cluster is not set — add it under "
                   "global.external_labels with this cluster's id (ADR-401)")
_IDENTITY_UNKNOWN = ("this file has no `global` section, so it cannot tell whether "
                     "external_labels.da_cluster is set — check the running Prometheus "
                     "with `da-tools byo-check prometheus --prometheus <url>`")
#: (the config's text, the judgement) — the three outcomes and their edges.
_IDENTITY_CASES = {
    "set": ("global:\n  external_labels:\n    da_cluster: cluster-a\n" + _JOB,
            {"status": "set", "value": "cluster-a",
             "detail": "external_labels.da_cluster = cluster-a"}),
    "global-without-external-labels": (
        "global:\n  scrape_interval: 15s\n" + _JOB,
        {"status": "missing", "value": None, "detail": _IDENTITY_UNSET}),
    "other-external-labels": (
        "global:\n  external_labels:\n    env: prod\n" + _JOB,
        {"status": "missing", "value": None, "detail": _IDENTITY_UNSET}),
    "empty-value": (
        "global:\n  external_labels:\n    da_cluster: ''\n" + _JOB,
        {"status": "missing", "value": None, "detail": _IDENTITY_UNSET}),
    "empty-global": (
        "global: {}\n" + _JOB,
        {"status": "missing", "value": None, "detail": _IDENTITY_UNSET}),
    # written on a scrape job, it is not the external label
    "on-a-job-only": (
        "global:\n  scrape_interval: 15s\nscrape_configs:\n- job_name: a\n"
        "  static_configs: [{targets: [h], labels: {da_cluster: cluster-a}}]\n",
        {"status": "missing", "value": None, "detail": _IDENTITY_UNSET}),
    "no-global": (_JOB, {"status": "unknown", "value": None, "detail": _IDENTITY_UNKNOWN}),
}


def _identity_param():
    return pytest.mark.parametrize("text, expected", list(_IDENTITY_CASES.values()),
                                   ids=list(_IDENTITY_CASES))


class TestExternalTenant:
    """#4434: `tenant` among the external labels is warned about, rc unchanged."""

    def test_it_is_warned_about_on_stderr(self, tmp_path, monkeypatch, capsys):
        import onboard_platform as op
        from _lib_exitcodes import emit_result
        path = tmp_path / "prometheus.yml"
        path.write_text("global:\n  external_labels:\n    da_cluster: c1\n    tenant: db-a\n"
                        + _JOB, encoding="utf-8")
        monkeypatch.setattr("sys.argv", ["onboard_platform.py", "--scrape-config", str(path),
                                          "-o", str(tmp_path / "out")])
        try:
            rc = emit_result(op.main())
        except SystemExit as exc:
            rc = exc.code
        assert rc == 0
        err = capsys.readouterr().err
        assert any(line.startswith("  WARN: external_labels.tenant is set ('db-a')")
                   for line in err.splitlines()), err


class TestClusterIdentity:
    def _main(self, monkeypatch, argv):
        import onboard_platform as op
        from _lib_exitcodes import emit_result
        monkeypatch.setattr("sys.argv", ["onboard_platform.py", *argv])
        try:
            return emit_result(op.main())
        except SystemExit as exc:
            return exc.code

    @_identity_param()
    def test_the_judgement_of_the_parsed_document(self, tmp_path, text, expected):
        import onboard_platform as op
        path = tmp_path / "prometheus.yml"
        path.write_text(text, encoding="utf-8")
        assert op.analyze_cluster_identity(op.parse_prometheus_config(path)) == expected

    def test_a_configmap_is_judged_on_its_prometheus_yml(self, tmp_path):
        import onboard_platform as op
        inner = _IDENTITY_CASES["set"][0]
        path = tmp_path / "cm.yaml"
        path.write_text(yaml.dump({"apiVersion": "v1", "kind": "ConfigMap",
                                   "metadata": {"name": "prom"},
                                   "data": {"prometheus.yml": inner}}), encoding="utf-8")
        assert op.analyze_cluster_identity(op.parse_prometheus_config(path))["status"] == "set"

    @_identity_param()
    def test_the_json_report_carries_it_and_the_exit_code_does_not_change(
            self, tmp_path, monkeypatch, capsys, text, expected):
        """A finding like a job without a tenant mapping: reported, rc 0."""
        import json
        path = tmp_path / "prometheus.yml"
        path.write_text(text, encoding="utf-8")
        rc = self._main(monkeypatch, ["--scrape-config", str(path), "--json", "--dry-run"])
        doc = json.loads(capsys.readouterr().out)
        assert rc == 0
        assert doc["cluster_identity"] == expected
        # one place: not repeated under the phase
        assert "cluster_identity" not in doc["phases"]["phase3"]["summary"]

    @_identity_param()
    def test_stderr_and_the_analysis_file_say_it(self, tmp_path, monkeypatch, capsys,
                                                 text, expected):
        path = tmp_path / "prometheus.yml"
        path.write_text(text, encoding="utf-8")
        out = tmp_path / "out"
        assert self._main(monkeypatch, ["--scrape-config", str(path), "-o", str(out)]) == 0
        prefix = {"set": "  Cluster identity: ", "missing": "  WARN: cluster identity: ",
                  "unknown": "  NOTE: cluster identity: "}[expected["status"]]
        assert prefix + expected["detail"] in capsys.readouterr().err.splitlines()
        written = yaml.safe_load(
            (out / ".onboard" / "scrape-analysis.yaml").read_text(encoding="utf-8"))
        assert written["cluster_identity"] == expected

    # A config with no scrape_configs: Phase 3 has no result (rc 1 on its
    # own, as before), and the verdict is still in every output.
    _NO_JOBS = {
        "set": ("global:\n  external_labels:\n    da_cluster: cluster-a\n",
                _IDENTITY_CASES["set"][1]),
        "missing": ("global:\n  scrape_interval: 15s\n",
                    _IDENTITY_CASES["global-without-external-labels"][1]),
        "unknown": ("rule_files: []\n", _IDENTITY_CASES["no-global"][1]),
    }

    @pytest.mark.parametrize("text, expected", list(_NO_JOBS.values()), ids=list(_NO_JOBS))
    def test_no_scrape_configs_json_report_has_it(self, tmp_path, monkeypatch, capsys,
                                                  text, expected):
        import json
        path = tmp_path / "prometheus.yml"
        path.write_text(text, encoding="utf-8")
        rc = self._main(monkeypatch, ["--scrape-config", str(path), "--json", "--dry-run"])
        doc = json.loads(capsys.readouterr().out)
        assert rc == 1  # unchanged: no phase produced a result
        assert doc["phases"] == {} and doc["cluster_identity"] == expected

    @pytest.mark.parametrize("text, expected", list(_NO_JOBS.values()), ids=list(_NO_JOBS))
    def test_no_scrape_configs_written_file_and_stderr_have_it(self, tmp_path, monkeypatch,
                                                               capsys, text, expected):
        path = tmp_path / "prometheus.yml"
        path.write_text(text, encoding="utf-8")
        out = tmp_path / "out"
        assert self._main(monkeypatch, ["--scrape-config", str(path), "-o", str(out)]) == 1
        captured = capsys.readouterr()
        prefix = {"set": "  Cluster identity: ", "missing": "  WARN: cluster identity: ",
                  "unknown": "  NOTE: cluster identity: "}[expected["status"]]
        assert prefix + expected["detail"] in captured.err.splitlines()
        analysis = out / ".onboard" / "scrape-analysis.yaml"
        assert yaml.safe_load(analysis.read_text(encoding="utf-8")) == {"cluster_identity": expected}
        assert str(analysis) in captured.out

    @pytest.mark.parametrize("text, expected", list(_NO_JOBS.values()), ids=list(_NO_JOBS))
    def test_no_scrape_configs_hints_have_it(self, tmp_path, monkeypatch, text, expected):
        import json
        path = tmp_path / "prometheus.yml"
        path.write_text(text, encoding="utf-8")
        am = tmp_path / "am.yaml"
        am.write_text(yaml.dump(make_am_config(
            routes=[{"matchers": ['tenant="t1"'], "receiver": "r"}],
            receivers=[{"name": "default"}, {"name": "r", "webhook_configs": [
                {"url": "https://hooks.example.com/x"}]}])), encoding="utf-8")
        out = tmp_path / "out"
        assert self._main(monkeypatch, ["--alertmanager-config", str(am),
                                        "--scrape-config", str(path), "-o", str(out)]) == 0
        hints = json.loads((out / "onboard-hints.json").read_text(encoding="utf-8"))
        assert hints["cluster_identity"] == expected

    def test_the_dry_run_summary_says_it(self, tmp_path, monkeypatch, capsys):
        path = tmp_path / "prometheus.yml"
        path.write_text("global:\n  scrape_interval: 15s\n", encoding="utf-8")
        self._main(monkeypatch, ["--scrape-config", str(path), "--dry-run"])
        captured = capsys.readouterr()
        assert f"  WARN: cluster identity: {_IDENTITY_UNSET}" in captured.err.splitlines()
        assert f"cluster_identity: missing — {_IDENTITY_UNSET}" in captured.out.splitlines()

    def test_no_prometheus_config_no_identity_anywhere(self, tmp_path, monkeypatch, capsys):
        import json
        am = tmp_path / "am.yaml"
        am.write_text(yaml.dump(make_am_config(
            routes=[{"matchers": ['tenant="t1"'], "receiver": "r"}],
            receivers=[{"name": "default"}, {"name": "r", "webhook_configs": [
                {"url": "https://hooks.example.com/x"}]}])), encoding="utf-8")
        out = tmp_path / "out"
        assert self._main(monkeypatch, ["--alertmanager-config", str(am), "-o", str(out)]) == 0
        assert "cluster_identity" not in json.loads(
            (out / "onboard-hints.json").read_text(encoding="utf-8"))
        assert not (out / ".onboard" / "scrape-analysis.yaml").exists()
        capsys.readouterr()
        assert self._main(monkeypatch, ["--alertmanager-config", str(am), "--json",
                                        "--dry-run"]) == 0
        assert "cluster_identity" not in json.loads(capsys.readouterr().out)

    @_identity_param()
    def test_the_onboarding_hints_carry_it(self, tmp_path, monkeypatch, text, expected):
        import json
        path = tmp_path / "prometheus.yml"
        path.write_text(text, encoding="utf-8")
        am = tmp_path / "am.yaml"
        am.write_text(yaml.dump(make_am_config(
            routes=[{"matchers": ['tenant="t1"'], "receiver": "r"}],
            receivers=[{"name": "default"}, {"name": "r", "webhook_configs": [
                {"url": "https://hooks.example.com/x"}]}])),
            encoding="utf-8")
        out = tmp_path / "out"
        assert self._main(monkeypatch, ["--alertmanager-config", str(am),
                                        "--scrape-config", str(path), "-o", str(out)]) == 0
        hints = json.loads((out / "onboard-hints.json").read_text(encoding="utf-8"))
        assert hints["tenants"] == ["t1"]
        assert hints["cluster_identity"] == expected

    def test_hints_without_phase_3_have_no_cluster_identity(self):
        assert "cluster_identity" not in _build_onboard_hints(None, None, None)

    def test_the_judgement_is_the_shared_one(self):
        """One reading: what federation-check and byo-check judge with."""
        import onboard_platform as op
        import _lib_cluster_identity as lib
        assert op.cluster_identity is lib.cluster_identity
        assert op.config_external_labels is lib.config_external_labels
        assert op.CLUSTER_IDENTITY_UNSET is lib.CLUSTER_IDENTITY_UNSET

    def test_the_shared_judgement_is_the_one_called(self, monkeypatch):
        """A private copy of the judgement in onboard_platform would not see this."""
        import onboard_platform as op
        seen = []
        monkeypatch.setattr(op, "config_external_labels",
                            lambda config: seen.append(config) or {"da_cluster": "x"})
        doc = {"scrape_configs": []}
        assert op.analyze_cluster_identity(doc)["value"] == "x"
        assert seen == [doc]

    def test_the_file_is_parsed_once(self, tmp_path, monkeypatch):
        """The scrape jobs and the identity come from one parsed document."""
        import onboard_platform as op
        import _lib_consumer_read
        path = tmp_path / "prometheus.yml"
        path.write_text(_IDENTITY_CASES["set"][0], encoding="utf-8")
        calls = []
        real = _lib_consumer_read.prometheus_config
        monkeypatch.setattr(_lib_consumer_read, "prometheus_config",
                            lambda *a, **kw: calls.append(1) or real(*a, **kw))
        assert self._main(monkeypatch, ["--scrape-config", str(path), "--dry-run"]) == 0
        assert len(calls) == 1

    def test_the_relabel_suggestion_does_not_write_the_cluster_label(self):
        """`da_cluster` comes from the external labels, never from relabelling."""
        analysis = analyze_relabel_configs({"job_name": "a"})
        assert "da_cluster" not in yaml.dump(analysis["suggestions"])
