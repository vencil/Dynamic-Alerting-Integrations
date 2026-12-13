"""test_threshold_alerts.py — threshold key → 告警名，從 rule pack 反查。

config-diff 的 Affected Alerts 欄與 patch-config --diff 過去用 key 的拼法
猜告警名（mysql_connection_usage_percent → *MysqlConnections*），猜出來的名字 rule pack
裡不存在。這裡釘住三件事：
  1. 名字取自 rule pack，含只經 recording rule 間接讀 key 的告警；
  2. 找不到 rule pack 時回「不知道」（None），不回空集合、不猜；
  3. image 出貨的 pack 清單與 repo 裡引用閾值的 pack 一致——少出貨一個，
     該 pack 的 key 會被報成「沒有告警讀它」，那是 fail-OPEN。
"""
import os
import sys
import textwrap
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts" / "tools" / "ops"))
sys.path.insert(0, str(REPO / "scripts" / "tools"))
sys.path.insert(0, str(REPO / "scripts" / "tools" / "lint"))

import _threshold_alerts as ta  # noqa: E402

import _lib_consumer_read as cr  # noqa: E402

# #3471: the repo's rule packs as the declaration lists them — `.yml` too, so
# the image roster below cannot fail open on a pack this glob would not see.
REPO_PACKS = cr.RULE_PACKS.files_under(REPO)


@pytest.fixture
def fresh_index(monkeypatch):
    """每個測試重新載入索引（模組層快取會跨測試殘留）。"""
    monkeypatch.setattr(ta, "_INDEX_CACHE", None)
    monkeypatch.setattr(ta, "_INDEX_LOADED", False)
    monkeypatch.setattr(ta, "_WARNED", False)


class TestRealRulePacks:

    def test_a_key_maps_to_the_alerts_the_pack_names(self, fresh_index):
        assert ta.alerts_for_key("mysql_connection_usage_percent") == (
            "MariaDBHighConnections", "MariaDBSystemBottleneck")

    def test_the_critical_sibling_is_a_different_key(self, fresh_index):
        """`mysql_connection_usage_percent` 不可吃到 `mysql_connection_usage_percent_critical` 的告警。"""
        assert ta.alerts_for_key("mysql_connection_usage_percent_critical") == (
            "MariaDBHighConnectionsCritical",)
        assert "MariaDBHighConnectionsCritical" not in ta.alerts_for_key(
            "mysql_connection_usage_percent")

    @pytest.mark.parametrize("key", [
        "container_cpu", "container_cpu_throttle", "container_memory"])
    def test_keys_compared_inside_a_recording_rule_still_reach_alerts(
            self, fresh_index, key):
        """這三個 key 沒有任何告警直接引用，只看告警 expr 會報成沒人讀。"""
        assert ta.alerts_for_key(key)

    def test_a_dimensional_key_reaches_its_base_keys_alerts(self, fresh_index):
        assert ta.alerts_for_key('mysql_connection_usage_percent{instance="a"}') == \
            ta.alerts_for_key("mysql_connection_usage_percent")

    def test_a_key_no_alert_reads_is_empty_not_unknown(self, fresh_index):
        assert ta.alerts_for_key("no_such_threshold_key") == ()


class TestIndexFromSyntheticPacks:

    def _write(self, path, body):
        path.write_text(textwrap.dedent(body), encoding="utf-8")
        return path

    def test_an_alert_reading_a_recording_that_compares_the_key(self, tmp_path):
        pack = self._write(tmp_path / "rule-pack-x.yaml", """\
            groups:
              - name: g
                rules:
                  - record: tenant:alert_threshold:x_load
                    expr: max by(tenant) (user_threshold{metric="load"})
                  - record: x:load_high:core
                    expr: tenant:x_load:max > on(tenant) tenant:alert_threshold:x_load
                  - alert: XLoadHigh
                    expr: x:load_high:core
                  - alert: XDirect
                    expr: tenant:x:max > on(tenant) tenant_version:alert_threshold:x_other
            """)
        index = ta.build_index([pack])
        assert index == {"x_load": ("XLoadHigh",), "x_other": ("XDirect",)}

    def test_recording_cycles_terminate(self, tmp_path):
        pack = self._write(tmp_path / "rule-pack-x.yaml", """\
            groups:
              - name: g
                rules:
                  - record: a:b
                    expr: c:d + tenant:alert_threshold:k
                  - record: c:d
                    expr: a:b
                  - alert: A
                    expr: c:d > 1
            """)
        assert ta.build_index([pack]) == {"k": ("A",)}

    def test_a_label_value_spelling_a_key_or_a_recording_is_not_a_read(self, tmp_path):
        """#4219: what a rule reads comes from its parse tree. The text scan
        took the key and the recording name inside these strings as reads."""
        pack = self._write(tmp_path / "rule-pack-x.yaml", """\
            groups:
              - name: g
                rules:
                  - record: x:load_high:core
                    expr: tenant:x_load:max > on(tenant) tenant:alert_threshold:x_load
                  - alert: XLabelled
                    expr: >-
                      label_replace(tenant:x:max, "k",
                      "tenant:alert_threshold:x_other x:load_high:core", "", "") > 1
            """)
        assert ta.build_index([pack]) == {}


class TestLocatingThePacks:

    def test_flat_layout_wins(self, tmp_path):
        (tmp_path / "rule-pack-a.yaml").write_text("groups: []\n", encoding="utf-8")
        assert ta.find_rule_pack_paths(tmp_path) == [tmp_path / "rule-pack-a.yaml"]

    def test_repo_layout_is_found_by_marker(self, tmp_path):
        (tmp_path / "Makefile").write_text("", encoding="utf-8")
        (tmp_path / "rule-packs").mkdir()
        (tmp_path / "rule-packs" / "rule-pack-a.yaml").write_text(
            "groups: []\n", encoding="utf-8")
        tools = tmp_path / "scripts" / "tools" / "ops"
        tools.mkdir(parents=True)
        assert ta.find_rule_pack_paths(tools) == [
            tmp_path / "rule-packs" / "rule-pack-a.yaml"]

    def test_this_checkout_finds_the_repo_packs(self):
        assert ta.find_rule_pack_paths() == REPO_PACKS

    def test_no_packs_means_unknown_and_one_warning(
            self, fresh_index, monkeypatch, capsys):
        monkeypatch.setattr(ta, "find_rule_pack_paths", lambda here=None: [])
        assert ta.alerts_for_key("mysql_connection_usage_percent") is None
        assert ta.alerts_for_key("pg_connections") is None
        err = capsys.readouterr().err
        assert err.count("affected alerts unknown") == 1

    def test_a_declared_pack_missing_is_unknown_not_none(
            self, fresh_index, monkeypatch, capsys):
        """A partial set would answer {} for what the missing pack reads."""
        kept = [p for p in REPO_PACKS if p.name != "rule-pack-mariadb.yaml"]
        assert len(kept) == len(REPO_PACKS) - 1
        monkeypatch.setattr(ta, "find_rule_pack_paths", lambda here=None: kept)
        assert ta.alerts_reading_metric("mysql_global_status_threads_connected") is None
        assert ta.alerts_for_key("mysql_connection_usage_percent") is None
        err = capsys.readouterr().err
        assert err.count("affected alerts unknown") == 1
        assert "rule-pack-mariadb.yaml" in err


class TestUnreadablePacksAreUnknownInBothTools:
    """#3206：pack 被 Prometheus 的 rule loader 拒收、或沒有 da-read，也是「不知道」，
    而且兩支工具的輸出都看得到——不可當成「沒有告警讀這個 key」（那是 fail-OPEN）。"""

    @pytest.fixture
    def refused_pack(self, fresh_index, monkeypatch, tmp_path, da_read_env):
        # `interval: 60` (a bare number) is a duration the loader refuses.
        pack = tmp_path / "rule-pack-x.yaml"
        pack.write_text(textwrap.dedent("""\
            groups:
              - name: g
                interval: 60
                rules:
                  - alert: XHigh
                    expr: tenant:x:max > on(tenant) tenant:alert_threshold:mysql_connection_usage_percent
            """), encoding="utf-8")
        monkeypatch.setattr(ta, "find_rule_pack_paths", lambda here=None: [pack])
        monkeypatch.setattr(ta, "_METRIC_READER_PACKS", frozenset({pack.name}))
        return pack

    @pytest.fixture
    def no_da_read(self, fresh_index, monkeypatch, tmp_path):
        monkeypatch.setenv("DA_READ_BINARY", str(tmp_path / "no-such-da-read"))

    def test_a_refused_pack_is_unknown_and_named(self, refused_pack, capsys):
        assert ta.alerts_for_key("mysql_connection_usage_percent") is None
        err = capsys.readouterr().err
        assert err.count("affected alerts unknown") == 1
        assert str(refused_pack) in err

    def test_no_da_read_is_unknown_and_named(self, no_da_read, capsys):
        assert ta.alerts_for_key("mysql_connection_usage_percent") is None
        err = capsys.readouterr().err
        assert err.count("affected alerts unknown") == 1
        assert "no-such-da-read" in err

    @pytest.mark.parametrize("cause", ["refused_pack", "no_da_read"])
    def test_config_diff_table_says_unknown(self, cause, request):
        request.getfixturevalue(cause)
        import config_diff as cd
        lines = []
        cd._render_thresholds({"db-a": [{"key": "mysql_connection_usage_percent", "old": 50,
                                         "new": 70, "change": "modified"}]}, lines)
        row = next(ln for ln in lines if "mysql_connection_usage_percent" in ln)
        assert row.split("|")[5].strip() == "unknown", row

    @pytest.mark.parametrize("cause", ["refused_pack", "no_da_read"])
    def test_patch_config_diff_says_unknown(self, cause, request, capsys):
        request.getfixturevalue(cause)
        import patch_config as pc
        assert pc.find_affected_alerts("mysql_connection_usage_percent") is None
        pc.print_result({"tenant": "t", "metric_key": "mysql_connection_usage_percent",
                         "file": "t.yaml", "changed": True, "status": "dry_run",
                         "written": False, "after": {"value": "70", "state": "custom: 70"},
                         "affected_alerts": None})
        out = capsys.readouterr().out
        assert "Affected alerts: unknown" in out
        assert "Affected alerts: none" not in out


class TestImageShipsEveryPackThatReadsAThreshold:
    """image 裡 _threshold_alerts 讀的是 build.sh 搬進去的 pack。

    build.sh 搬的是 ``_shipped_set`` 算出來的集合；pack 經由
    ``_rule_packs_generated.SHIPS_WITH``（由 registry 生成）進入那個集合。
    """

    def _threshold_packs(self):
        return {p.name for p in REPO_PACKS
                if "alert_threshold:" in p.read_text(encoding="utf-8")}

    def test_the_image_ships_them(self):
        from _shipped_set import compute_tree
        shipped = {os.path.basename(p) for p in compute_tree().repo_data_files()
                   if os.path.basename(p).startswith("rule-pack-")}
        assert shipped == self._threshold_packs()
        # The image answers "unknown" for good when a declared one is not shipped.
        assert ta._METRIC_READER_PACKS <= shipped

    def test_they_ship_because_the_module_it_imports_declares_them(self):
        """The packs ride on the generated module, so the list is written once."""
        import _rule_packs_generated as gen
        assert {os.path.basename(p) for p in gen.SHIPS_WITH} == \
            self._threshold_packs()
        # the import is what pulls the generated module (and so the packs) in
        assert ta.THRESHOLD_PACKS is gen.THRESHOLD_PACKS


class TestMetricReaders:
    """#4481: which platform alerts read a raw metric, for migrate-rule's
    report — through recording rules, and only from the threshold packs the
    registry declares (the custom-alerts pack is tenant-authored)."""

    def _write(self, path, body):
        path.write_text(textwrap.dedent(body), encoding="utf-8")
        return path

    _PACK = """\
        groups:
          - name: g
            rules:
              - record: x:load:max
                expr: max by(tenant) (x_load_raw)
              - alert: XLoadHigh
                expr: x:load:max > on(tenant) tenant:alert_threshold:x_load
              - alert: XDown
                expr: x_up == 0
        """

    def test_a_raw_metric_read_through_a_recording_names_the_alert_and_its_keys(
            self, tmp_path, monkeypatch):
        pack = self._write(tmp_path / "rule-pack-x.yaml", self._PACK)
        monkeypatch.setattr(ta, "_METRIC_READER_PACKS", frozenset({pack.name}))
        readers = ta._build([pack])[1]
        assert readers["x_load_raw"] == {"XLoadHigh": ("x_load",)}
        assert readers["x_up"] == {"XDown": ()}
        assert "x:load:max" not in readers  # a recording rule is not a raw metric
        assert not any(n.startswith("tenant:alert_threshold:") for n in readers)

    def test_a_pack_the_registry_does_not_declare_names_no_reader(self, tmp_path, monkeypatch):
        pack = self._write(tmp_path / "rule-pack-custom-alerts.yaml", self._PACK)
        monkeypatch.setattr(ta, "_METRIC_READER_PACKS", frozenset({"rule-pack-x.yaml"}))
        index, readers = ta._build([pack])
        assert readers == {}
        assert index == {"x_load": ("XLoadHigh",)}  # the key index is unchanged

    def test_the_real_custom_alerts_pack_is_not_a_platform_reader(self, fresh_index):
        assert "rule-pack-custom-alerts.yaml" not in ta._METRIC_READER_PACKS
        readers = ta.alerts_reading_metric("mysql_global_status_threads_connected")
        assert readers and "MariaDBHighConnections" in readers
        assert not [a for a in readers if a.startswith("Custom")], readers

    def test_a_critical_tier_read_as_the_base_series_is_the_critical_key(self, fresh_index):
        """rule-pack-kubernetes reads container_cpu_critical as
        ``alert_threshold:container_cpu{severity="critical"}``; taken as the
        base key, the report gave the critical alert the base key's default."""
        readers = ta.alerts_reading_metric("container_cpu_usage_seconds_total")
        assert readers["PodContainerHighCPUCritical"] == ("container_cpu_critical",)
        assert readers["PodContainerHighCPU"] == ("container_cpu",)
        assert ta.alerts_for_key("container_cpu_critical") == ("PodContainerHighCPUCritical",)
