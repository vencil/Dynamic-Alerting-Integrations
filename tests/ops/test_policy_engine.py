"""
test_policy_engine.py — Policy-as-Code 引擎測試。

覆蓋範圍：
- DSL 運算子（required/forbidden/equals/gte/lte/matches/one_of/contains）
- 條件式規則（when 子句）
- 萬用字元目標
- Tenant 配置載入
- 策略載入（_defaults.yaml / standalone）
- 報告生成（text/JSON）
- CLI 整合
- 邊界情況
"""
import json
import os
import subprocess
import sys
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "tools"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "tools", "ops"))

import policy_engine as pe
from _lib_exitcodes import CallerError, emit_result  # noqa: E402  (#3216: in-process main() → exit status)


# ═══════════════════════════════════════════════════════════════════
# Fixtures
# ═══════════════════════════════════════════════════════════════════

@pytest.fixture
def sample_config():
    """典型 tenant 配置。"""
    return {
        "mysql_connection_usage_percent": "80",
        "mysql_threads_running": "70",
        "container_memory": "85",
        "_routing": {
            "receiver": {
                "type": "webhook",
                "url": "https://hooks.example.com/alerts",
            },
            "group_wait": "30s",
            "repeat_interval": "4h",
        },
        "_metadata": {
            "runbook_url": "https://runbooks.example.com/db-a",
            "owner": "platform-team",
            "tier": "production",
        },
        "_severity_dedup": "enable",
    }


@pytest.fixture
def make_rule():
    """快速建立 PolicyRule 的 factory。"""
    def _make(**kwargs):
        defaults = {
            "name": "test-rule",
            "description": "測試規則",
            "target": "_routing",
            "operator": "required",
        }
        defaults.update(kwargs)
        return pe.PolicyRule(**defaults)
    return _make


# ═══════════════════════════════════════════════════════════════════
# TestPolicyRule
# ═══════════════════════════════════════════════════════════════════

class TestPolicyRule:
    """PolicyRule 資料模型驗證。"""

    def test_valid_rule_creation(self, make_rule):
        """合法規則能正常建立。"""
        rule = make_rule()
        assert rule.name == "test-rule"
        assert rule.severity == "error"

    def test_invalid_operator_raises(self):
        """無效運算子應拋出 ValueError。"""
        with pytest.raises(ValueError, match="unknown operator"):
            pe.PolicyRule(
                name="bad", description="", target="x",
                operator="invalid_op"
            )

    def test_invalid_severity_raises(self):
        """無效嚴重度應拋出 ValueError。"""
        with pytest.raises(ValueError, match="unknown severity"):
            pe.PolicyRule(
                name="bad", description="", target="x",
                operator="required", severity="critical"
            )

    def test_default_values(self, make_rule):
        """預設值正確設定。"""
        rule = make_rule()
        assert rule.value is None
        assert rule.when is None
        assert rule.exclude_tenants == []


# ═══════════════════════════════════════════════════════════════════
# TestResolveTarget
# ═══════════════════════════════════════════════════════════════════

class TestResolveTarget:
    """目標路徑解析測試。"""

    def test_simple_key(self, sample_config):
        """簡單 key 查找成功。"""
        found, val = pe._resolve_target(sample_config, "mysql_connection_usage_percent")
        assert found is True
        assert val == "80"

    def test_dot_path(self, sample_config):
        """dot-path 嵌套查找成功。"""
        found, val = pe._resolve_target(sample_config, "_routing.receiver.type")
        assert found is True
        assert val == "webhook"

    def test_missing_key(self, sample_config):
        """不存在的 key 回傳 (False, None)。"""
        found, val = pe._resolve_target(sample_config, "nonexistent")
        assert found is False
        assert val is None

    def test_missing_nested_key(self, sample_config):
        """不存在的嵌套 key 回傳 (False, None)。"""
        found, val = pe._resolve_target(sample_config, "_routing.nonexistent.deep")
        assert found is False

    def test_wildcard_match(self, sample_config):
        """萬用字元匹配多個 key。"""
        found, val = pe._resolve_target(sample_config, "mysql_*")
        assert found is True
        assert isinstance(val, dict)
        assert "mysql_connection_usage_percent" in val
        assert "mysql_threads_running" in val

    def test_wildcard_no_match(self, sample_config):
        """萬用字元無匹配回傳 (False, None)。"""
        found, val = pe._resolve_target(sample_config, "redis_*")
        assert found is False


# ═══════════════════════════════════════════════════════════════════
# TestEvaluateOperator — parametrized
# ═══════════════════════════════════════════════════════════════════

class TestEvaluateOperator:
    """運算子評估測試。"""

    @pytest.mark.parametrize("actual,expected_result", [
        ("hello", True),
        ("", False),
        (None, False),
        ({"a": 1}, True),
        ({}, False),
        ([], False),
        ([1], True),
    ], ids=["string", "empty-string", "none", "dict", "empty-dict", "empty-list", "list"])
    def test_required(self, actual, expected_result):
        """required 運算子正確判斷非空值。"""
        assert pe._evaluate_operator("required", actual, None) == expected_result

    @pytest.mark.parametrize("actual,expected_result", [
        (None, True),
        ("value", False),
        (0, False),
    ], ids=["none", "has-value", "zero"])
    def test_forbidden(self, actual, expected_result):
        """forbidden 運算子正確判斷不存在。"""
        assert pe._evaluate_operator("forbidden", actual, None) == expected_result

    @pytest.mark.parametrize("actual,expected_val,expected_result", [
        ("webhook", "webhook", True),
        ("webhook", "email", False),
        (80, "80", True),
    ], ids=["match", "mismatch", "numeric-string"])
    def test_equals(self, actual, expected_val, expected_result):
        """equals 運算子以字串比較。"""
        assert pe._evaluate_operator("equals", actual, expected_val) == expected_result

    def test_not_equals(self):
        """not_equals 運算子。"""
        assert pe._evaluate_operator("not_equals", "a", "b") is True
        assert pe._evaluate_operator("not_equals", "a", "a") is False

    @pytest.mark.parametrize("op,actual,expected_val,expected_result", [
        ("gte", "80", "70", True),
        ("gte", "70", "70", True),
        ("gte", "60", "70", False),
        ("lte", "60", "70", True),
        ("lte", "70", "70", True),
        ("lte", "80", "70", False),
        ("gt", "80", "70", True),
        ("gt", "70", "70", False),
        ("lt", "60", "70", True),
        ("lt", "70", "70", False),
    ], ids=[
        "gte-above", "gte-equal", "gte-below",
        "lte-below", "lte-equal", "lte-above",
        "gt-above", "gt-equal",
        "lt-below", "lt-equal",
    ])
    def test_comparison_numeric(self, op, actual, expected_val, expected_result):
        """數值比較運算子。"""
        assert pe._evaluate_operator(op, actual, expected_val) == expected_result

    @pytest.mark.parametrize("actual,expected_val,expected_result", [
        ("5m", "4m", True),    # 300 >= 240
        ("30s", "1m", False),  # 30 < 60
        ("1h", "30m", True),   # 3600 >= 1800
    ], ids=["5m>=4m", "30s<1m", "1h>=30m"])
    def test_comparison_duration(self, actual, expected_val, expected_result):
        """Duration 比較運算子。"""
        assert pe._evaluate_operator("gte", actual, expected_val) == expected_result

    def test_matches(self):
        """matches 正則匹配。"""
        assert pe._evaluate_operator("matches", "https://hooks.example.com", r"^https://") is True
        assert pe._evaluate_operator("matches", "http://unsafe.com", r"^https://") is False

    def test_matches_invalid_regex(self):
        """無效正則不崩潰，回傳 False。"""
        assert pe._evaluate_operator("matches", "test", r"[invalid") is False

    def test_one_of(self):
        """one_of 清單匹配。"""
        assert pe._evaluate_operator("one_of", "webhook", ["webhook", "email", "slack"]) is True
        assert pe._evaluate_operator("one_of", "teams", ["webhook", "email"]) is False

    def test_one_of_non_list(self):
        """one_of 非清單參數回傳 False。"""
        assert pe._evaluate_operator("one_of", "a", "a") is False

    def test_contains(self):
        """contains 字串包含。"""
        assert pe._evaluate_operator("contains", "hello world", "world") is True
        assert pe._evaluate_operator("contains", "hello", "world") is False

    def test_non_numeric_comparison(self):
        """非數值比較回傳 False。"""
        assert pe._evaluate_operator("gte", "abc", "def") is False

    @pytest.mark.parametrize("op,expected_val,want_one,want_two", [
        ("equals", "mariadb", True, False),
        ("equals", "redis", False, False),
        ("not_equals", "mariadb", False, False),
        ("not_equals", "redis", True, False),
        ("not_equals", "kafka", True, True),
        ("matches", "^red", False, False),
        ("matches", "^(maria|red)", True, True),
        ("one_of", ["redis", "kafka"], False, False),
        ("one_of", ["mariadb", "redis"], True, True),
        ("one_of", ["mariadb", "postgresql"], True, False),
        ("contains", "maria", True, False),
        ("contains", "d", True, True),
        ("contains", "red", False, False),
    ])
    def test_list_value_is_read_element_by_element(self, op, expected_val, want_one, want_two):
        """#3771、#4097：`_expected_exporters` 是 list；一元素 list 等同它代表的純量。主規則的約束要每個
        元素都成立（五個值運算子都是）。"""
        assert pe._evaluate_operator(op, ["mariadb"], expected_val) is want_one
        assert pe._evaluate_operator(op, ["mariadb", "redis"], expected_val) is want_two
        # 一元素 list 與原本的純量同讀
        assert pe._evaluate_operator(op, "mariadb", expected_val) is want_one

    def test_list_cannot_slip_past_an_allowlist(self):
        """#3771 審查：one_of 是 allowlist，列表裡有一個不在清單內就是違規。"""
        assert pe._evaluate_operator("one_of", ["mariadb", "oracle"],
                                     ["mariadb", "postgresql"]) is False
        assert pe._evaluate_operator("matches", ["prod-a", "dev-b"], "^prod-") is False
        # 第三輪審查：equals／contains 也不能拿來夾帶。
        assert pe._evaluate_operator("equals", ["mariadb", "oracle"], "mariadb") is False
        assert pe._evaluate_operator("contains", ["mariadb", "oracle"], "maria") is False

    def test_a_per_cluster_entry_is_compared_whole(self):
        """#4097：`_expected_exporters` 的元素是整個條目。`mariadb@east` 不等於 `mariadb`——
        沒有「以 kind 比對」的運算子；要以 kind 為準，寫 matches。"""
        entries = ["mariadb@east", "mariadb@west"]
        assert pe._evaluate_operator("one_of", entries, ["mariadb", "postgresql"]) is False
        assert pe._evaluate_operator("equals", ["mariadb@east"], "mariadb") is False
        assert pe._evaluate_operator("not_equals", entries, "mariadb") is True
        assert pe._evaluate_operator("one_of", entries, ["mariadb@east", "mariadb@west"]) is True
        assert pe._evaluate_operator("matches", entries, "^mariadb(@|$)") is True
        assert pe._evaluate_operator("matches", entries + ["redis"], "^mariadb(@|$)") is False
        # when：任一元素成立即成立，同樣是整個條目
        when = {"target": "_expected_exporters", "operator": "one_of", "value": ["mariadb"]}
        assert pe._evaluate_when({"_expected_exporters": entries}, when) is False
        when = {"target": "_expected_exporters", "operator": "matches", "value": "^mariadb(@|$)"}
        assert pe._evaluate_when({"_expected_exporters": entries + ["redis"]}, when) is True

    def test_empty_list_value(self):
        """空 list：只滿足 not_equals。"""
        for op, val in [("equals", "x"), ("matches", "x"), ("one_of", ["x"]), ("contains", "x")]:
            assert pe._evaluate_operator(op, [], val) is False, op
        assert pe._evaluate_operator("not_equals", [], "x") is True


# ═══════════════════════════════════════════════════════════════════
# TestEvaluateWhen
# ═══════════════════════════════════════════════════════════════════

class TestEvaluateWhen:
    """when 條件子句測試。"""

    @pytest.mark.parametrize("when,want", [
        ({"target": "_expected_exporters", "operator": "one_of", "value": ["mariadb", "postgresql"]}, True),
        ({"target": "_expected_exporters", "operator": "one_of", "value": ["kafka"]}, False),
        ({"target": "_expected_exporters", "operator": "matches", "value": "^red"}, True),
        ({"target": "_expected_exporters", "operator": "not_equals", "value": "mariadb"}, False),
        ({"target": "_expected_exporters", "operator": "equals", "value": "redis"}, True),
        ({"target": "_expected_exporters", "operator": "contains", "value": "red"}, True),
    ])
    def test_when_on_a_list_holds_for_some_element(self, when, want):
        """#3771 審查：when 問的是「規則適不適用」，多 DB 租戶不能因全稱語意逃過約束；
        主規則的 one_of／matches 仍要每個元素都成立。"""
        config = {"_expected_exporters": ["mariadb", "redis"]}
        assert pe._evaluate_when(config, when) is want
        if when["operator"] in ("one_of", "matches", "equals", "contains") and want:
            assert pe._evaluate_operator(when["operator"], ["mariadb", "redis"], when["value"]) is False

    def test_rule_guarded_by_when_one_of_still_applies_to_a_multi_db_tenant(self):
        rule = pe.PolicyRule(name="r", description="", target="_metadata.owner",
                             operator="required",
                             when={"target": "_expected_exporters", "operator": "one_of",
                                   "value": ["mariadb", "postgresql"]})
        config = {"_expected_exporters": ["mariadb", "redis"]}
        assert len(pe.evaluate_rule(rule, "t-a", config)) == 1

    @pytest.mark.parametrize("tags,violations", [
        (["prod"], 0),
        (["prod", "other"], 0),
        (["other"], 1),
        (["a", "b"], 1),
        ([], 0),    # 空列表與沒寫同讀（written_config 濾掉 exporter 補的空值）
        (None, 0),  # 沒寫 tags：when 不成立，與舊的 contains（找不到就跳過）一致
    ])
    def test_documented_tag_presence_recipe(self, tags, violations):
        """#3771 CodeRabbit：cli-reference 與 changelog 寫的「要求列表含某個 tag」配方——
        `when: not_equals prod` 加主規則 `equals prod`。單寫 `when` 或改用 `one_of` 都不等價
        （`one_of: [prod]` 拒收 [prod, other]）；文件改寫法時這裡要一起改。
        值經 `written_config` 讀出，與 evaluate-policy 同一條路（審查：空列表在那裡
        等同沒寫，直接餵 dict 會得到文件沒在講的那一層的答案）。"""
        from types import SimpleNamespace
        import _lib_tenant_values as tv
        rules = pe.rules_from_policy_data({"policies": [{
            "name": "need-prod", "target": "_metadata.tags", "operator": "equals",
            "value": "prod",
            "when": {"target": "_metadata.tags", "operator": "not_equals", "value": "prod"},
        }]})
        metadata = {"tags": [] if tags is None else tags, "owner": "o"}
        config = tv.written_config(SimpleNamespace(effective_config={}), metadata)
        assert len(pe.evaluate_rule(rules[0], "t-a", config)) == violations

    def test_when_required_true(self, sample_config):
        """when required 條件成立。"""
        when = {"target": "_routing", "operator": "required"}
        assert pe._evaluate_when(sample_config, when) is True

    def test_when_required_false(self, sample_config):
        """when required 條件不成立。"""
        when = {"target": "_nonexistent", "operator": "required"}
        assert pe._evaluate_when(sample_config, when) is False

    def test_when_equals(self, sample_config):
        """when equals 條件判斷。"""
        when = {"target": "_severity_dedup", "operator": "equals", "value": "enable"}
        assert pe._evaluate_when(sample_config, when) is True

    def test_when_empty_target(self, sample_config):
        """when 空 target 預設通過。"""
        when = {"target": "", "operator": "required"}
        assert pe._evaluate_when(sample_config, when) is True

    def test_when_forbidden(self, sample_config):
        """when forbidden 條件。"""
        when = {"target": "_routing", "operator": "forbidden"}
        assert pe._evaluate_when(sample_config, when) is False


# ═══════════════════════════════════════════════════════════════════
# TestEvaluateRule
# ═══════════════════════════════════════════════════════════════════

class TestEvaluateRule:
    """單一規則評估測試。"""

    def test_required_pass(self, make_rule, sample_config):
        """必填欄位存在 → 通過。"""
        rule = make_rule(target="_routing", operator="required")
        violations = pe.evaluate_rule(rule, "db-a", sample_config)
        assert len(violations) == 0

    def test_required_fail(self, make_rule, sample_config):
        """必填欄位不存在 → 違規。"""
        rule = make_rule(target="_nonexistent", operator="required")
        violations = pe.evaluate_rule(rule, "db-a", sample_config)
        assert len(violations) == 1
        assert violations[0].severity == "error"

    def test_dot_path_equals(self, make_rule, sample_config):
        """嵌套路徑 equals 檢查。"""
        rule = make_rule(
            target="_routing.receiver.type",
            operator="equals", value="webhook"
        )
        violations = pe.evaluate_rule(rule, "db-a", sample_config)
        assert len(violations) == 0

    def test_dot_path_equals_fail(self, make_rule, sample_config):
        """嵌套路徑 equals 不匹配 → 違規。"""
        rule = make_rule(
            target="_routing.receiver.type",
            operator="equals", value="pagerduty"
        )
        violations = pe.evaluate_rule(rule, "db-a", sample_config)
        assert len(violations) == 1

    def test_when_condition_skips(self, make_rule, sample_config):
        """when 條件不成立 → 跳過規則。"""
        rule = make_rule(
            target="_routing.receiver.type",
            operator="equals", value="pagerduty",
            when={"target": "_nonexistent", "operator": "required"},
        )
        violations = pe.evaluate_rule(rule, "db-a", sample_config)
        assert len(violations) == 0

    def test_when_condition_evaluates(self, make_rule, sample_config):
        """when 條件成立 → 評估規則。"""
        rule = make_rule(
            target="_routing.receiver.type",
            operator="equals", value="pagerduty",
            when={"target": "_severity_dedup", "operator": "equals", "value": "enable"},
        )
        violations = pe.evaluate_rule(rule, "db-a", sample_config)
        assert len(violations) == 1

    def test_exclude_tenant(self, make_rule, sample_config):
        """排除的 tenant 不評估。"""
        rule = make_rule(
            target="_nonexistent", operator="required",
            exclude_tenants=["db-a"],
        )
        violations = pe.evaluate_rule(rule, "db-a", sample_config)
        assert len(violations) == 0

    def test_wildcard_target_pass(self, make_rule, sample_config):
        """萬用字元匹配全部通過。"""
        rule = make_rule(target="mysql_*", operator="lte", value="100")
        violations = pe.evaluate_rule(rule, "db-a", sample_config)
        assert len(violations) == 0

    def test_wildcard_target_fail(self, make_rule, sample_config):
        """萬用字元匹配部分違規。"""
        rule = make_rule(target="mysql_*", operator="lte", value="50")
        violations = pe.evaluate_rule(rule, "db-a", sample_config)
        assert len(violations) == 2  # mysql_connection_usage_percent=80, mysql_threads_running=70

    def test_wildcard_required_no_match(self, make_rule, sample_config):
        """萬用字元 required 無匹配 → 違規。"""
        rule = make_rule(target="redis_*", operator="required")
        violations = pe.evaluate_rule(rule, "db-a", sample_config)
        assert len(violations) == 1

    def test_forbidden_pass(self, make_rule):
        """forbidden 欄位不存在 → 通過。"""
        rule = make_rule(target="_dangerous", operator="forbidden")
        violations = pe.evaluate_rule(rule, "db-a", {"mysql_threads_running": "80"})
        assert len(violations) == 0

    def test_forbidden_fail(self, make_rule, sample_config):
        """forbidden 欄位存在 → 違規。"""
        rule = make_rule(target="_routing", operator="forbidden")
        violations = pe.evaluate_rule(rule, "db-a", sample_config)
        assert len(violations) == 1

    def test_duration_gte(self, make_rule, sample_config):
        """Duration gte 比較。"""
        rule = make_rule(
            target="_routing.repeat_interval",
            operator="gte", value="1h",
        )
        violations = pe.evaluate_rule(rule, "db-a", sample_config)
        assert len(violations) == 0  # 4h >= 1h

    def test_matches_url_pattern(self, make_rule, sample_config):
        """matches regex 驗證 HTTPS URL。"""
        rule = make_rule(
            target="_routing.receiver.url",
            operator="matches", value=r"^https://",
        )
        violations = pe.evaluate_rule(rule, "db-a", sample_config)
        assert len(violations) == 0

    def test_one_of_receiver_type(self, make_rule, sample_config):
        """one_of 驗證 receiver type。"""
        rule = make_rule(
            target="_routing.receiver.type",
            operator="one_of",
            value=["webhook", "pagerduty", "slack"],
        )
        violations = pe.evaluate_rule(rule, "db-a", sample_config)
        assert len(violations) == 0

    def test_nonexistent_target_non_required(self, make_rule):
        """不存在的目標 + 非 required/forbidden 運算子 → 靜默跳過。"""
        rule = make_rule(
            target="_routing.receiver.type",
            operator="equals", value="webhook",
        )
        violations = pe.evaluate_rule(rule, "db-a", {"mysql_threads_running": "80"})
        assert len(violations) == 0  # No _routing → skip


# ═══════════════════════════════════════════════════════════════════
# TestEvaluatePolicies
# ═══════════════════════════════════════════════════════════════════

class TestEvaluatePolicies:
    """多 tenant 多規則評估測試。"""

    def test_all_pass(self, make_rule, sample_config):
        """所有 tenant 通過所有規則。"""
        rules = [
            make_rule(name="r1", target="_routing", operator="required"),
            make_rule(name="r2", target="_metadata", operator="required"),
        ]
        result = pe.evaluate_policies(rules, {"db-a": sample_config})
        assert result.passed is True
        assert result.error_count == 0
        assert result.tenants_evaluated == 1
        assert result.rules_evaluated == 2

    def test_mixed_violations(self, make_rule, sample_config):
        """混合違規結果。"""
        rules = [
            make_rule(name="r1", target="_routing", operator="required"),
            make_rule(name="r2", target="_nonexistent", operator="required", severity="warning"),
        ]
        configs = {
            "db-a": sample_config,
            "db-b": {"mysql_threads_running": "80"},  # 缺少 _routing 和 _nonexistent
        }
        result = pe.evaluate_policies(rules, configs)
        assert result.tenants_evaluated == 2
        # db-a: r1 pass, r2 warning | db-b: r1 error, r2 warning
        assert result.error_count == 1
        assert result.warning_count == 2

    def test_empty_tenants(self, make_rule):
        """空 tenant 清單。"""
        rules = [make_rule()]
        result = pe.evaluate_policies(rules, {})
        assert result.passed is True
        assert result.tenants_evaluated == 0

    def test_retired_spellings_are_the_exporters_rule(self, make_rule, da_guard_env):
        """#3556: a rule's retired spelling is read by the exporter's rule
        (`da-guard key-spellings`), the dimensional shapes included — a
        wildcard written in the retired spelling reaches a dimensional key,
        which the Python copy this replaced did not, and an exact
        `<alias>_critical{…}` target names the canonical key."""
        from _registry_lib import DEPRECATED_KEY_ALIASES
        legacy, canon = next(iter(DEPRECATED_KEY_ALIASES.items()))
        dim, crit = canon + '{db="a"}', canon + '_critical{db="a"}'
        config = {dim: 5, crit: 9}
        rules = [make_rule(name="wild", target=legacy + "*", operator="lte", value=3),
                 make_rule(name="exact", target=legacy + '_critical{db="a"}', operator="lte", value=3)]
        result = pe.evaluate_policies(rules, {"t": config})
        got = sorted((v.rule_name, v.target) for v in result.violations)
        assert got == [("exact", legacy + '_critical{db="a"}'), ("wild", crit), ("wild", dim)], got


# ═══════════════════════════════════════════════════════════════════
# TestLoadPolicies
# ═══════════════════════════════════════════════════════════════════

class TestLoadPolicies:
    """策略載入測試。"""

    def test_load_from_defaults(self, tmp_path):
        """從 _defaults.yaml 的 _policies section 載入。"""
        policy_file = tmp_path / "_defaults.yaml"
        policy_file.write_text("""
defaults:
  mysql_threads_running: 80

_policies:
  - name: routing-required
    description: "所有租戶必須配置路由"
    target: _routing
    operator: required
    severity: error
  - name: metadata-recommended
    description: "建議配置 metadata"
    target: _metadata
    operator: required
    severity: warning
""", encoding="utf-8")

        rules = pe.load_policies(str(policy_file))
        assert len(rules) == 2
        assert rules[0].name == "routing-required"
        assert rules[0].severity == "error"
        assert rules[1].severity == "warning"

    def test_load_from_standalone(self, tmp_path):
        """從獨立 policy 檔案載入。"""
        policy_file = tmp_path / "policies.yaml"
        policy_file.write_text("""
policies:
  - name: https-only
    description: "Webhook must use HTTPS"
    target: _routing.receiver.url
    operator: matches
    value: "^https://"
""", encoding="utf-8")

        rules = pe.load_policies(str(policy_file))
        assert len(rules) == 1
        assert rules[0].name == "https-only"

    def test_load_nonexistent_file(self):
        """#3797：不存在的檔案不是「沒有規則」——讀不到就拋，不回空清單（那曾讓
        讀到一半消失的 --policy 讀成「No policy rules found」、rc 0）。"""
        with pytest.raises(OSError):
            pe.load_policies("/nonexistent/file.yaml")

    def test_load_no_policies_key(self, tmp_path):
        """沒有 policies 或 _policies key 回傳空清單。"""
        f = tmp_path / "empty.yaml"
        f.write_text("defaults:\n  mysql_threads_running: 80\n", encoding="utf-8")
        rules = pe.load_policies(str(f))
        assert rules == []

    def test_load_invalid_rule_refused(self, tmp_path):
        """#2961: 無效規則不再跳過（跳過的規則等於通過），整份拒收並點名。"""
        f = tmp_path / "mixed.yaml"
        f.write_text("""
policies:
  - name: valid-rule
    description: test
    target: _routing
    operator: required
  - name: bad-rule
    description: test
    target: x
    operator: INVALID_OP
""", encoding="utf-8")
        with pytest.raises(pe.InvalidPolicyRules) as exc:
            pe.load_policies(str(f))
        assert len(exc.value.problems) == 1
        assert "rule #1" in exc.value.problems[0] and "INVALID_OP" in exc.value.problems[0]

    def test_load_with_when_clause(self, tmp_path):
        """載入含 when 子句的規則。"""
        f = tmp_path / "conditional.yaml"
        f.write_text("""
policies:
  - name: critical-pagerduty
    description: "Critical needs PagerDuty"
    target: _routing.receiver.type
    operator: equals
    value: pagerduty
    when:
      target: _metadata.tier
      operator: equals
      value: production
""", encoding="utf-8")
        rules = pe.load_policies(str(f))
        assert len(rules) == 1
        assert rules[0].when is not None
        assert rules[0].when["target"] == "_metadata.tier"


# ═══════════════════════════════════════════════════════════════════
# TestLoadPolicyInputs（#2115 0-B：讀 Go 的答案，不讀租戶檔字面）
# ═══════════════════════════════════════════════════════════════════

def _write_tree(root, files):
    for rel, body in files.items():
        f = root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(body, encoding="utf-8")
    return root


@pytest.mark.usefixtures("da_guard_env")
class TestLoadPolicyInputs:
    """`load_policy_inputs`：閾值看 served-values，保留鍵看 effective，`_routing` 看路由產生器。

    取代原本的 TestLoadTenantConfigs（守的是舊契約：只讀根目錄租戶檔、平面檔以檔名當租戶、
    空檔登記成 `{}` 租戶）。新契約下平面檔與空檔都不是租戶（Go 列進 `skipped`、印 WARN），
    子目錄裡的租戶照常出現；四個位置的值一致性在 tests/shared/test_served_values_policy_readers_matrix.py。
    """

    def test_thresholds_are_served_and_reserved_keys_are_written_plus_inherited(self, tmp_path):
        d = _write_tree(tmp_path, {
            "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n",
            "tenant-a.yaml": "tenants:\n  tenant-a:\n    _silent_mode: disable\n",
            "team/tenant-b.yaml": "tenants:\n  tenant-b:\n    mysql_connection_usage_percent: '70'\n",
        })
        inputs = pe.load_policy_inputs(str(d))
        assert sorted(inputs.views) == ["tenant-a", "tenant-b"]   # 子目錄的租戶在
        a, b = inputs.views["tenant-a"], inputs.views["tenant-b"]
        assert a["mysql_connection_usage_percent"] == pe.ServedThreshold((("00:00", "24:00", 80.0),))
        assert b["mysql_connection_usage_percent"] == pe.ServedThreshold((("00:00", "24:00", 70.0),))
        assert a["_silent_mode"] == "disable"          # 寫法
        # Go 自動補的預設值不算有寫
        assert "_severity_dedup" not in a and "_metadata" not in a and "_silent_mode" not in b
        assert "_routing" not in a                     # 沒有規則讀它就不載入

    def test_an_unserved_retired_spelling_is_keyed_canonically(self, tmp_path):
        """#3556: a threshold the config carries but /metrics does not serve,
        written in a #1231 retired spelling, is in the view under the
        exporter's canonical spelling, so a rule naming the canonical key
        finds it configured."""
        from _registry_lib import DEPRECATED_KEY_ALIASES
        legacy, canon = next(iter(DEPRECATED_KEY_ALIASES.items()))
        d = _write_tree(tmp_path, {
            "_defaults.yaml": f"defaults:\n  {canon}: 80\n",
            "tenant-a.yaml": f"tenants:\n  tenant-a:\n    {legacy}_critical{{db=\"a\"}}: '90'\n",
        })
        view = pe.load_policy_inputs(str(d)).views["tenant-a"]
        assert isinstance(view.get(canon + '_critical{db="a"}'), pe.Unserved), view

    def test_flat_and_empty_files_are_not_tenants(self, tmp_path, capsys):
        """行為變更：沒有 `tenants:` 的檔（含空檔）不再以檔名當租戶，stderr 逐檔 WARN。"""
        d = _write_tree(tmp_path, {
            "_defaults.yaml": "defaults:\n  mysql_connection_usage_percent: 80\n",
            "flat-a.yaml": "mysql_connection_usage_percent: '70'\n",
            "placeholder.yaml": "# tenant placeholder, no keys yet\n",
            "tenant-b.yaml": "tenants:\n  tenant-b: {}\n",
        })
        inputs = pe.load_policy_inputs(str(d))
        assert sorted(inputs.views) == ["tenant-b"]
        err = capsys.readouterr().err
        assert "WARN: flat-a.yaml: declares no tenant" in err, err
        assert "WARN: placeholder.yaml:" in err, err

    def test_routing_is_the_route_generators_resolution(self, tmp_path):
        """`_routing`：`_routing_defaults` 與租戶 `_routing` 合併、`{{tenant}}` 代換後的結果。"""
        d = _write_tree(tmp_path, {
            "_defaults.yaml": ("defaults:\n  mysql_connection_usage_percent: 80\n_routing_defaults:\n"
                               "  receiver:\n    type: webhook\n"
                               "    url: https://hooks.example.com/{{tenant}}\n"
                               "  group_wait: 30s\n"),
            "tenant-a.yaml": "tenants:\n  tenant-a:\n    _routing:\n      group_wait: 10s\n",
            "tenant-b.yaml": "tenants:\n  tenant-b: {}\n",
        })
        views = pe.load_policy_inputs(str(d), routing=True).views
        assert views["tenant-a"]["_routing"]["receiver"]["url"] == "https://hooks.example.com/tenant-a"
        assert views["tenant-a"]["_routing"]["group_wait"] == "10s"
        assert views["tenant-b"]["_routing"]["group_wait"] == "30s"   # 只靠繼承

    def test_rules_read_routing(self, make_rule):
        assert pe.rules_read_routing([make_rule(target="_routing.receiver.url")])
        assert pe.rules_read_routing([make_rule(target="_rout*")])
        assert pe.rules_read_routing([make_rule(target="mysql_connection_usage_percent", operator="lte", value=1,
                                                when={"target": "_routing", "operator": "required"})])
        assert not pe.rules_read_routing([make_rule(target="_routing_profile"),
                                          make_rule(target="mysql_connection_usage_percent")])


# ═══════════════════════════════════════════════════════════════════
# TestReports
# ═══════════════════════════════════════════════════════════════════

class TestReports:
    """報告生成測試。"""

    def test_text_report_pass(self):
        """通過時的文字報告。"""
        result = pe.PolicyResult(tenants_evaluated=2, rules_evaluated=3)
        text = pe.generate_text_report(result, "en")
        assert "All policies passed" in text
        assert "Tenants: 2" in text

    def test_text_report_fail(self):
        """違規時的文字報告。"""
        result = pe.PolicyResult(
            tenants_evaluated=1, rules_evaluated=1,
            violations=[pe.Violation(
                tenant="db-a", rule_name="test", description="desc",
                severity="error", target="_routing", message="missing",
            )],
        )
        text = pe.generate_text_report(result, "en")
        assert "db-a" in text
        assert "✗" in text
        assert "FAIL" in text

    def test_text_report_zh(self):
        """中文報告。"""
        result = pe.PolicyResult(tenants_evaluated=1, rules_evaluated=1)
        text = pe.generate_text_report(result, "zh")
        assert "策略評估報告" in text
        assert "所有策略均通過" in text

    def test_text_report_warning_icon(self):
        """警告用 ⚠ 圖示。"""
        result = pe.PolicyResult(
            tenants_evaluated=1, rules_evaluated=1,
            violations=[pe.Violation(
                tenant="db-a", rule_name="test", description="desc",
                severity="warning", target="_metadata", message="missing",
            )],
        )
        text = pe.generate_text_report(result, "en")
        assert "⚠" in text

    def test_json_report(self):
        """JSON 報告結構正確。"""
        result = pe.PolicyResult(
            tenants_evaluated=2, rules_evaluated=3,
            violations=[pe.Violation(
                tenant="db-a", rule_name="r1", description="d",
                severity="error", target="t", message="m",
            )],
        )
        report = pe.generate_json_report(result)
        assert report["tenants_evaluated"] == 2
        assert report["passed"] is False
        assert len(report["violations"]) == 1
        assert report["violations"][0]["tenant"] == "db-a"

    def test_json_report_passed(self):
        """JSON 報告 — 全通過。"""
        result = pe.PolicyResult(tenants_evaluated=1, rules_evaluated=1)
        report = pe.generate_json_report(result)
        assert report["passed"] is True
        assert report["violations"] == []


# ═══════════════════════════════════════════════════════════════════
# TestCLI
# ═══════════════════════════════════════════════════════════════════

# #2115 0-B: `--config-dir` reads tenants through da-guard, so a tenant is a
# `tenants:` entry (a flat file is not one) and a threshold is what /metrics
# serves — a key with no declared default is not served, hence the defaults.
def _cli(*args):
    """The CLI as shipped: its caller-error envelope is `run()`'s (#3276)."""
    return subprocess.run([sys.executable, pe.__file__, *args], capture_output=True,
                          text=True, encoding="utf-8", timeout=120)


_THRESHOLD_DEFAULTS = "defaults:\n  mysql_threads_running: 70\n"
_TENANT_A = "tenants:\n  tenant-a:\n    mysql_threads_running: '80'\n"


@pytest.mark.usefixtures("da_guard_env")
class TestCLI:
    """CLI 整合測試。"""

    def test_main_no_policies(self, tmp_path, capsys):
        """無策略規則（目錄存在但空）→ 正常退出（訊息走 stderr，#1112）。"""
        (tmp_path / "tenant-a.yaml").write_text(_TENANT_A, encoding="utf-8")
        exit_code = emit_result(pe.main(["--config-dir", str(tmp_path)]))
        assert exit_code == 0
        assert "No policy rules found" in capsys.readouterr().err

    def test_main_nonexistent_config_dir_exits_caller_error(self, tmp_path, capsys):
        """不存在的 --config-dir → EXIT_CALLER_ERROR（2），非 vacuous pass。

        對照 test_main_no_policies（存在但空 = 0）：typo 掉的路徑不該讓
        `policy-engine --config-dir <typo> --ci && promote` 靜默放行。
        """
        missing = tmp_path / "does-not-exist"
        proc = _cli("--config-dir", str(missing))
        assert proc.returncode == 2, proc.stderr
        assert f"--config-dir {missing}: " in proc.stderr

    def test_main_nonexistent_config_dir_json_envelope(self, tmp_path, capsys):
        """不存在的 --config-dir + --json → rc 2、stderr 點名；stdout 是空的
        （#3558：CallerError 不帶文件，lib 不再補 envelope）。"""
        missing = tmp_path / "does-not-exist"
        proc = _cli("--config-dir", str(missing), "--json")
        assert proc.returncode == 2, proc.stderr
        assert proc.stdout == "", proc.stdout
        assert f"--config-dir {missing}" in proc.stderr, proc.stderr

    # ── #1651: --policy supplied but not a file ──────────────────────

    def test_main_policy_empty_string_is_caller_error(self, tmp_path, capsys):
        """`--policy ''` → 2，stderr 看得見 ''（`!r`）。

        ⛔ 之前 `if args.policy:` 把 '' 送進「省略」分支 → "No policy rules
        found" + exit 0。'' 是 SUPPLIED（未設定的 shell 變數展開就是它）。
        """
        (tmp_path / "tenant-a.yaml").write_text(_TENANT_A, encoding="utf-8")
        proc = _cli("--config-dir", str(tmp_path), "--policy", "")
        assert proc.returncode == 2, proc.stderr
        assert "--policy '': " in proc.stderr

    def test_main_policy_missing_file_is_caller_error(self, tmp_path, capsys):
        """`--policy <typo>` → 2 並指名路徑（之前 load_yaml_file → None → [] → 0）。"""
        (tmp_path / "tenant-a.yaml").write_text(_TENANT_A, encoding="utf-8")
        missing = tmp_path / "nope.yaml"
        proc = _cli("--config-dir", str(tmp_path), "--policy", str(missing))
        assert proc.returncode == 2, proc.stderr
        assert f"--policy {missing}: " in proc.stderr
        assert "Do not drop the flag" in proc.stderr or "不要靠拿掉" in proc.stderr

    def test_main_policy_missing_file_json_envelope(self, tmp_path, capsys):
        """同上 + --json → rc 2；stdout 是空的（#3558：CallerError 不帶文件）。"""
        (tmp_path / "tenant-a.yaml").write_text(_TENANT_A, encoding="utf-8")
        missing = tmp_path / "nope.yaml"
        proc = _cli("--config-dir", str(tmp_path), "--policy", str(missing), "--json")
        assert proc.returncode == 2, proc.stderr
        assert proc.stdout == "", proc.stdout
        assert f"--policy {missing}: " in proc.stderr

    # ── #1651 blind-review follow-up: --policy IS a file but cannot be read ──
    # Measured on HEAD before the fix (820c7785): `policies: [` and a cp950
    # file both escaped `_lib_io.load_yaml_file` as a traceback — rc 1 and
    # 0 bytes of stdout under --json; a top-level list / scalar returned rc 0
    # with "No policy rules found" because `"policies" in "a str"` is a
    # substring test.

    @staticmethod
    def _tenant_dir(tmp_path):
        cfg = tmp_path / "cfg"
        cfg.mkdir()
        (cfg / "_defaults.yaml").write_text(_THRESHOLD_DEFAULTS, encoding="utf-8")
        (cfg / "tenant-a.yaml").write_text(_TENANT_A, encoding="utf-8")
        return cfg

    def test_main_policy_invalid_yaml_is_caller_error(self, tmp_path, capsys):
        """`--policy <file with 'policies: ['>` → 2 naming the path and "not valid YAML".

        Before the fix: yaml.parser.ParserError traceback, rc 1.
        """
        cfg = self._tenant_dir(tmp_path)
        pol = tmp_path / "broken.yaml"
        pol.write_text("policies: [\n", encoding="utf-8")
        exit_code = emit_result(pe.main(["--config-dir", str(cfg), "--policy", str(pol)]))
        assert exit_code == 2
        captured = capsys.readouterr()
        assert captured.out == ""
        assert repr(str(pol)) in captured.err
        assert "not valid YAML" in captured.err or "不是有效的 YAML" in captured.err
        assert "Traceback" not in captured.err

    def test_main_policy_non_utf8_is_caller_error(self, tmp_path, capsys):
        """`--policy <cp950 bytes>` → 2 naming the path and "not valid UTF-8".

        Before the fix: UnicodeDecodeError traceback, rc 1 (it is a ValueError,
        so an `except OSError` would not have caught it either).
        """
        cfg = self._tenant_dir(tmp_path)
        pol = tmp_path / "cp950.yaml"
        pol.write_bytes("測試: 1\n".encode("cp950"))
        # #3797: the declared document's refusal (rc 2 through `run()`).
        with pytest.raises(CallerError) as exc:
            pe.main(["--config-dir", str(cfg), "--policy", str(pol)])
        assert str(exc.value).startswith(f"--policy {pol}: not valid UTF-8"), str(exc.value)
        assert exc.value.reason == "file_unreadable"

    @pytest.mark.parametrize("body, kind", [
        ("- a\n- b\n", "list"),
        ("just a string\n", "str"),
    ], ids=["top-level-list", "top-level-scalar"])
    def test_main_policy_top_level_not_mapping_is_caller_error(
            self, tmp_path, capsys, body, kind):
        """A top-level list / scalar → 2 naming the path and the actual type.

        Before the fix: rc 0 "No policy rules found" — for a str,
        `"policies" in data` was a substring test that happened to be False.
        """
        cfg = self._tenant_dir(tmp_path)
        pol = tmp_path / "shape.yaml"
        pol.write_text(body, encoding="utf-8")
        exit_code = emit_result(pe.main(["--config-dir", str(cfg), "--policy", str(pol)]))
        assert exit_code == 2
        err = capsys.readouterr().err
        assert repr(str(pol)) in err
        assert kind in err
        assert "mapping" in err
        assert "No policy rules found" not in err
        assert "未找到策略規則" not in err

    @pytest.mark.parametrize("body, said", [
        ("policies: [\n", "is not valid YAML (syntax_error)"),
        ("- a\n", "is not a mapping (the top level is a sequence"),
    ], ids=["invalid-yaml", "top-level-list"])  # cp950: the declaration's (non_utf8 above)
    def test_main_policy_unusable_file_json_envelope(self, tmp_path, capsys, body, said):
        """Same three shapes + --json → rc 2, stdout empty, the cause on
        stderr (#3617: an rc-2 early exit prints no document; it used to be
        one caller_error envelope with reason `policy_file_invalid`).

        Before the fix: 0 bytes of stdout (traceback) for the first two, and
        a `no_policies` / passed:true envelope with rc 0 for the list.
        """
        cfg = self._tenant_dir(tmp_path)
        pol = tmp_path / "shape.yaml"
        if isinstance(body, bytes):
            pol.write_bytes(body)
        else:
            pol.write_text(body, encoding="utf-8")
        exit_code = emit_result(pe.main(["--config-dir", str(cfg), "--policy", str(pol), "--json"]))
        assert exit_code == 2
        captured = capsys.readouterr()
        assert captured.out == ""               # #3617: no document
        assert said in captured.err, captured.err
        assert repr(str(pol)) in captured.err

    def test_main_policy_valid_file_still_evaluates(self, tmp_path, capsys):
        """control: a valid mapping with `policies:` still loads and evaluates
        — the guard lets it through and the one rule is applied (rc 0).
        """
        cfg = self._tenant_dir(tmp_path)
        pol = tmp_path / "good.yaml"
        pol.write_text(
            "policies:\n"
            "  - name: threads-exists\n"
            "    target: mysql_threads_running\n"
            "    operator: required\n",
            encoding="utf-8")
        exit_code = emit_result(pe.main(["--config-dir", str(cfg), "--policy", str(pol), "--json"]))
        assert exit_code == 0
        doc = json.loads(capsys.readouterr().out)
        assert doc["rules_evaluated"] == 1
        assert doc["tenants_evaluated"] == 1
        assert doc["passed"] is True
        assert doc.get("status") != "caller_error"

    def test_main_policy_empty_file_is_still_no_rules(self, tmp_path, capsys):
        """control: an EMPTY policy file parses to None and stays the #1649
        "no rules" content axis (rc 0), not a caller error."""
        cfg = self._tenant_dir(tmp_path)
        pol = tmp_path / "empty.yaml"
        pol.write_text("", encoding="utf-8")
        exit_code = emit_result(pe.main(["--config-dir", str(cfg), "--policy", str(pol)]))
        assert exit_code == 0
        err = capsys.readouterr().err
        assert "No policy rules found" in err or "未找到策略規則" in err

    def test_main_policy_omitted_says_specify_policy(self, tmp_path, capsys):
        """control：省略 --policy、目錄存在但無 _defaults.yaml → 0，訊息建議 --policy。"""
        (tmp_path / "tenant-a.yaml").write_text(_TENANT_A, encoding="utf-8")
        exit_code = emit_result(pe.main(["--config-dir", str(tmp_path)]))
        assert exit_code == 0
        err = capsys.readouterr().err
        assert "specify --policy" in err or "指定 --policy" in err

    def test_main_policy_file_without_rules_names_it(self, tmp_path, capsys):
        """control：--policy 存在但沒有規則（`policies: []`）→ 仍 0（#1649），但訊息不再叫人「指定 --policy」。
        #2961: 不認得的頂層鍵（`polices:`）不再算「沒有規則」，見 TestInvalidRules。"""
        (tmp_path / "tenant-a.yaml").write_text(_TENANT_A, encoding="utf-8")
        pol = tmp_path / "empty-policy.yaml"
        pol.write_text("policies: []\n", encoding="utf-8")
        exit_code = emit_result(pe.main(["--config-dir", str(tmp_path), "--policy", str(pol)]))
        assert exit_code == 0
        err = capsys.readouterr().err
        assert "No policy rules found" in err or "未找到策略規則" in err
        assert "specify --policy" not in err
        assert "指定 --policy" not in err
        assert repr(str(pol)) in err

    def test_main_no_policies_json_envelope(self, tmp_path, capsys):
        """#1112: 無策略規則 + --json → stdout 仍是恰好一份 JSON（report schema 歸零）。"""
        (tmp_path / "tenant-a.yaml").write_text(_TENANT_A, encoding="utf-8")
        exit_code = emit_result(pe.main(["--config-dir", str(tmp_path), "--json"]))
        assert exit_code == 0
        doc = json.loads(capsys.readouterr().out)
        assert doc["status"] == "no_policies"
        assert doc["violations"] == []
        assert doc["error_count"] == 0
        assert doc["passed"] is True

    def test_main_spellings_failure_is_the_loads_failure(self, tmp_path, capsys, monkeypatch):
        """#3556: evaluating asks da-guard for the #1231 spellings; a da-guard
        that cannot answer (one older than `key-spellings`) is rc 2 with the
        load's message, not an internal error with a traceback."""
        import types
        (tmp_path / "_defaults.yaml").write_text(
            "_policies:\n  - {name: p, target: mysql_connection_usage_percent, operator: required}\n",
            encoding="utf-8")
        monkeypatch.setattr(pe, "load_policy_inputs",
                            lambda *a, **kw: types.SimpleNamespace(views={"t": {"mysql_connection_usage_percent": 1}}))

        def stale(_keys, **_kw):
            raise pe.ServedValuesError("da-guard key-spellings exited 2 — it is older than this tool",
                                       None, "", stale=True)
        monkeypatch.setattr(pe, "key_spellings", stale)
        exit_code = emit_result(pe.main(["--config-dir", str(tmp_path), "--ci"]))
        err = capsys.readouterr().err
        assert exit_code == 2, err
        assert "older than this tool" in err and "Traceback" not in err and "internal error" not in err, err

    def test_main_no_tenant_configs_json_is_rc_0(self, tmp_path, capsys, monkeypatch):
        """#1112 under --json (#3216): rules but no tenant read — the zeroed
        report goes out through run() and the run is rc 0, as without --json."""
        import types
        (tmp_path / "_defaults.yaml").write_text("""
_policies:
  - name: routing-required
    target: _routing
    operator: required
""", encoding="utf-8")
        monkeypatch.setattr(pe, "load_policy_inputs",
                            lambda *a, **kw: types.SimpleNamespace(views={}))
        exit_code = emit_result(pe.main(["--config-dir", str(tmp_path), "--json", "--ci"]))
        doc = json.loads(capsys.readouterr().out)
        assert (doc["status"], doc["rules_evaluated"]) == ("no_tenant_configs", 1)
        assert exit_code == 0

    def test_main_all_pass(self, tmp_path, capsys):
        """所有策略通過 → exit 0。"""
        (tmp_path / "_defaults.yaml").write_text(_THRESHOLD_DEFAULTS + """
_policies:
  - name: cpu-exists
    description: "CPU threshold must exist"
    target: mysql_threads_running
    operator: required
""", encoding="utf-8")
        (tmp_path / "tenant-a.yaml").write_text(_TENANT_A, encoding="utf-8")
        exit_code = emit_result(pe.main(["--config-dir", str(tmp_path)]))
        assert exit_code == 0

    def test_main_ci_fail(self, tmp_path, capsys):
        """CI 模式下有 error → exit 1。"""
        (tmp_path / "_defaults.yaml").write_text("""
_policies:
  - name: routing-required
    description: "Routing required"
    target: _routing
    operator: required
    severity: error
""", encoding="utf-8")
        (tmp_path / "tenant-a.yaml").write_text(_TENANT_A, encoding="utf-8")
        exit_code = emit_result(pe.main(["--config-dir", str(tmp_path), "--ci"]))
        assert exit_code == 1

    def test_main_ci_warning_only_pass(self, tmp_path, capsys):
        """CI 模式下只有 warning → exit 0。"""
        (tmp_path / "_defaults.yaml").write_text("""
_policies:
  - name: metadata-recommended
    description: "Metadata recommended"
    target: _metadata
    operator: required
    severity: warning
""", encoding="utf-8")
        (tmp_path / "tenant-a.yaml").write_text(_TENANT_A, encoding="utf-8")
        exit_code = emit_result(pe.main(["--config-dir", str(tmp_path), "--ci"]))
        assert exit_code == 0

    def test_main_json_output(self, tmp_path, capsys):
        """JSON 輸出格式。"""
        (tmp_path / "_defaults.yaml").write_text(_THRESHOLD_DEFAULTS + """
_policies:
  - name: test
    description: test
    target: mysql_threads_running
    operator: required
""", encoding="utf-8")
        (tmp_path / "tenant-a.yaml").write_text(_TENANT_A, encoding="utf-8")
        exit_code = emit_result(pe.main(["--config-dir", str(tmp_path), "--json"]))
        assert exit_code == 0
        output = capsys.readouterr().out
        data = json.loads(output)
        assert data["passed"] is True

    def test_main_standalone_policy(self, tmp_path, capsys):
        """獨立 policy 檔案載入。"""
        policy = tmp_path / "policy.yaml"
        policy.write_text("""
policies:
  - name: https-only
    description: "HTTPS only"
    target: _routing.receiver.url
    operator: matches
    value: "^https://"
""", encoding="utf-8")
        (tmp_path / "db-a.yaml").write_text(
            "_routing:\n  receiver:\n    url: https://safe.com\n",
            encoding="utf-8",
        )
        exit_code = emit_result(pe.main([
            "--config-dir", str(tmp_path),
            "--policy", str(policy),
        ]))
        assert exit_code == 0

    def test_main_no_tenants(self, tmp_path, capsys):
        """無 tenant 配置 → 正常退出。"""
        (tmp_path / "_defaults.yaml").write_text(_THRESHOLD_DEFAULTS + """
_policies:
  - name: test
    description: test
    target: x
    operator: required
""", encoding="utf-8")
        exit_code = emit_result(pe.main(["--config-dir", str(tmp_path)]))
        assert exit_code == 0


# ═══════════════════════════════════════════════════════════════════
# TestFormatViolationMsg
# ═══════════════════════════════════════════════════════════════════

class TestFormatViolationMsg:
    """違規訊息格式化測試。"""

    @pytest.mark.parametrize("operator,target,actual,expected,substring", [
        ("required", "_routing", None, None, "必填"),
        ("forbidden", "_dangerous", "yes", None, "禁止"),
        ("equals", "type", "email", "webhook", "期望等於"),
        ("not_equals", "type", "email", "email", "不得等於"),
        ("gte", "cpu", "50", "80", "≥"),
        ("lte", "cpu", "90", "80", "≤"),
        ("matches", "url", "http://x", "^https://", "匹配"),
        ("one_of", "type", "teams", ["webhook", "email"], "之一"),
        ("contains", "url", "foo.com", "example", "包含"),
    ], ids=[
        "required", "forbidden", "equals", "not_equals",
        "gte", "lte", "matches", "one_of", "contains",
    ])
    def test_message_format(self, operator, target, actual, expected, substring):
        """各運算子訊息格式正確包含關鍵字。"""
        msg = pe._format_violation_msg(operator, target, actual, expected)
        assert substring in msg


# ═══════════════════════════════════════════════════════════════════
# TestToComparable
# ═══════════════════════════════════════════════════════════════════

class TestToComparable:
    """值轉換測試。"""

    @pytest.mark.parametrize("value,expected_type", [
        (42, float),
        (3.14, float),
        ("100", float),
        ("5m", float),
        ("1h", float),
        ("abc", str),
    ], ids=["int", "float", "numeric-str", "duration-5m", "duration-1h", "non-numeric"])
    def test_type_conversion(self, value, expected_type):
        """正確轉換為可比較型別。"""
        result = pe._to_comparable(value)
        assert isinstance(result, expected_type)

    def test_duration_value(self):
        """Duration 轉換為正確秒數。"""
        assert pe._to_comparable("5m") == 300.0
        assert pe._to_comparable("1h") == 3600.0


# ═══════════════════════════════════════════════════════════════════
# TestInvalidRules (#2961)
# ═══════════════════════════════════════════════════════════════════

_RULE_OK = "  - name: cap\n    target: mysql_threads_running\n    operator: lte\n    value: 50\n"


@pytest.mark.usefixtures("da_guard_env")
class TestInvalidRules:
    """A rule the engine cannot read as written stops the run (rc 2) instead
    of being skipped or coerced — every shape below used to evaluate as
    passing (owner decision on #1516, 2026-10-14)."""

    @pytest.mark.parametrize("rule,needle", [
        ("  - name: cap\n    target: x\n    check: lte\n    value: 1\n",
         "the operator goes in `operator:`"),
        ("  - name: cap\n    target: x\n    operator: GTE\n    value: 1\n", "unknown operator 'GTE'"),
        ("  - name: cap\n    target: x\n    severity: fatal\n", "unknown severity 'fatal'"),
        ("  - name: cap\n    operator: required\n", "`target` must be a non-empty string"),
        ("  - name: cap\n    target: x\n    exclude_tenants: tenant-a\n",
         "`exclude_tenants` must be a list"),
        ("  - name: cap\n    target: x\n    when: x\n", "`when` must be a mapping"),
        ("  - name: cap\n    target: x\n    when: {targt: y}\n", "`when` has unknown key(s) ['targt']"),
        ("  - name: cap\n    target: x\n    when: {operator: required}\n", "`when.target`"),
        ("  - name: cap\n    target: x\n    when: {target: y, operator: nope}\n", "`when.operator` 'nope'"),
        ("  - just-a-string\n", "rule #1 is str, expected a mapping"),
        # #4765: a non-finite value compared with a threshold the exporter
        # always serves finite — never / always holds.
        ("  - name: cap\n    target: x\n    operator: equals\n    value: .nan\n",
         "`operator: equals` on 'x': nan is not a finite number"),
        ("  - name: cap\n    target: '*_cpu'\n    operator: not_equals\n    value: 1e999\n",
         "would always hold"),
        ("  - name: cap\n    target: x\n    operator: one_of\n    value: [1, .inf]\n",
         "inf is not a finite number"),
        ("  - name: cap\n    target: _metadata.owner\n    when: {target: x, operator: equals, value: -.inf}\n",
         "`when.operator: equals` on 'x'"),
        # A duration past float range reads as +inf, not a crash.
        ("  - name: cap\n    target: x\n    operator: one_of\n    value: ['" + "9" * 309 + "s']\n",
         "is not a finite number"),
    ], ids=["check-key", "operator", "severity", "no-target", "exclude-scalar", "when-scalar",
            "when-key", "when-no-target", "when-operator", "rule-not-mapping",
            "equals-nan", "wildcard-not-equals-overflow", "one-of-inf", "when-equals-minus-inf",
            "one-of-duration-overflow"])
    @pytest.mark.parametrize("source", ["defaults", "policy-file"])
    def test_invalid_rule_is_caller_error(self, rule, needle, source, tmp_path, capsys):
        (tmp_path / "tenant-a.yaml").write_text(_TENANT_A, encoding="utf-8")
        argv = ["--config-dir", str(tmp_path), "--ci", "--json"]
        if source == "defaults":
            (tmp_path / "_defaults.yaml").write_text("_policies:\n" + _RULE_OK + rule, encoding="utf-8")
        else:
            pol = tmp_path.parent / f"{tmp_path.name}-policy.yaml"
            pol.write_text("policies:\n" + _RULE_OK + rule, encoding="utf-8")
            argv += ["--policy", str(pol)]
        assert emit_result(pe.main(argv)) == 2
        out = capsys.readouterr()
        assert out.out == ""  # #3617: an rc-2 early exit prints no document
        assert needle in out.err
        assert "rule #1" in out.err   # the good rule #0 is not named

    def test_policies_not_a_list(self, tmp_path, capsys):
        (tmp_path / "tenant-a.yaml").write_text(_TENANT_A, encoding="utf-8")
        (tmp_path / "_defaults.yaml").write_text("_policies:\n  cap: {target: x}\n", encoding="utf-8")
        assert emit_result(pe.main(["--config-dir", str(tmp_path), "--ci"])) == 2
        assert "`_policies` is dict, expected a list of rules" in capsys.readouterr().err

    def test_empty_policies_is_still_no_rules(self, tmp_path, capsys):
        """`_policies:` with no value is no rules, rc 0 (#1649 content axis)."""
        (tmp_path / "tenant-a.yaml").write_text(_TENANT_A, encoding="utf-8")
        (tmp_path / "_defaults.yaml").write_text("_policies:\n", encoding="utf-8")
        assert emit_result(pe.main(["--config-dir", str(tmp_path), "--ci"])) == 0

    def test_policy_file_unknown_top_level_key(self, tmp_path, capsys):
        """`polices:` used to read as "no rules" at rc 0."""
        (tmp_path / "tenant-a.yaml").write_text(_TENANT_A, encoding="utf-8")
        pol = tmp_path.parent / f"{tmp_path.name}-policy.yaml"
        pol.write_text("polices:\n" + _RULE_OK, encoding="utf-8")
        assert emit_result(pe.main(["--config-dir", str(tmp_path), "--ci", "--json", "--policy", str(pol)])) == 2
        out = capsys.readouterr()
        assert out.out == ""  # #3617: an rc-2 early exit prints no document
        assert "unknown top-level key(s) ['polices']" in out.err

    @pytest.mark.parametrize("body", ["policies:\n" + _RULE_OK + "_policies:\n" + _RULE_OK,
                                      "policies:\n_policies:\n" + _RULE_OK],
                             ids=["both-lists", "null-hides-list"])
    def test_policy_file_with_both_keys(self, body, tmp_path, capsys):
        """Only one of the two is read; the other was ignored in silence."""
        (tmp_path / "tenant-a.yaml").write_text(_TENANT_A, encoding="utf-8")
        pol = tmp_path.parent / f"{tmp_path.name}-policy.yaml"
        pol.write_text(body, encoding="utf-8")
        assert emit_result(pe.main(["--config-dir", str(tmp_path), "--ci", "--policy", str(pol)])) == 2
        assert "both `policies:` and `_policies:`" in capsys.readouterr().err

    def test_valid_rules_still_evaluate(self, tmp_path, capsys):
        (tmp_path / "tenant-a.yaml").write_text(_TENANT_A, encoding="utf-8")
        (tmp_path / "_defaults.yaml").write_text(
            "defaults:\n  mysql_threads_running: 30\n_policies:\n" + _RULE_OK, encoding="utf-8")
        assert emit_result(pe.main(["--config-dir", str(tmp_path), "--ci"])) == 1   # tenant-a serves 80 > 50
# TestDocsPolicyExample (#2961)
# ═══════════════════════════════════════════════════════════════════

_DOCS_POLICY_EXAMPLES = [
    os.path.join(os.path.dirname(__file__), "..", "..", "docs", "getting-started", name)
    for name in ("for-domain-experts.md", "for-domain-experts.en.md")
]


def _docs_policy_block(path):
    """The one fenced ```yaml block in `path` that starts with `_policies:`."""
    import re
    with open(path, encoding="utf-8") as f:
        text = f.read()
    blocks = [b for b in re.findall(r"```yaml\n(.*?)```", text, re.S)
              if b.lstrip().startswith("_policies:")]
    assert len(blocks) == 1, f"{path}: expected one `_policies:` example, found {len(blocks)}"
    return blocks[0]


@pytest.mark.parametrize("path", _DOCS_POLICY_EXAMPLES, ids=["zh", "en"])
class TestDocsPolicyExample:
    """for-domain-experts 的 `_policies` 範例照抄就要真的生效（#2961）。

    範例曾寫 `check:`／`path:`：engine 不讀這兩個欄位、`operator` 缺省為
    `required`，於是範例的上限規則默默變成「欄位必須存在」，必違反的值也
    回 0。
    """

    def test_rules_use_only_fields_the_engine_reads(self, path):
        import dataclasses
        import yaml
        raw = yaml.safe_load(_docs_policy_block(path))["_policies"]
        known = {f.name for f in dataclasses.fields(pe.PolicyRule)}
        for rule in raw:
            assert set(rule) <= known, f"{rule.get('name')}: {sorted(set(rule) - known)}"
            # The default `required` must never stand in for a forgotten operator.
            assert "operator" in rule, rule.get("name")
            # `when` reads the same way one level down (default `required` too).
            when = rule.get("when")
            if when is not None:
                assert set(when) <= {"target", "operator", "value"}, rule.get("name")
                assert "operator" in when, rule.get("name")

    @pytest.mark.usefixtures("da_guard_env")
    def test_example_fails_ci_on_a_tree_that_breaks_it(self, path, tmp_path, capsys):
        """一個租戶沒有路由、一個超過上限：兩條規則都要響，error 那條讓 `--ci` 回 1。"""
        (tmp_path / "_defaults.yaml").write_text(
            "defaults:\n  mysql_connection_usage_percent: 80\n" + _docs_policy_block(path), encoding="utf-8")
        (tmp_path / "t-routed.yaml").write_text(
            "tenants:\n  t-routed:\n    mysql_connection_usage_percent: '99'\n    _routing:\n"
            "      receiver:\n        type: webhook\n        url: https://example.invalid/h\n",
            encoding="utf-8")
        (tmp_path / "t-bare.yaml").write_text(
            "tenants:\n  t-bare:\n    mysql_connection_usage_percent: '80'\n", encoding="utf-8")
        exit_code = emit_result(pe.main(["--config-dir", str(tmp_path), "--ci", "--json"]))
        doc = json.loads(capsys.readouterr().out)
        fired = sorted((v["tenant"], v["rule_name"], v["severity"]) for v in doc["violations"])
        assert fired == [("t-bare", "require-routing", "error"),
                         ("t-routed", "connection-usage-cap", "warning")]
        assert exit_code == 1


class TestNonFiniteRuleValue:
    """#4765: which rules the non-finite refusal reaches. A target that
    cannot name a threshold key (a reserved `_` key, a pattern starting with
    a literal `_`) keeps any value; a target that can, refuses one."""

    @staticmethod
    def _problem(**rule):
        from _lib_policy_rules import _rule_problem
        return _rule_problem(0, {"name": "r", **rule})

    @pytest.mark.parametrize("target", ["_metadata.owner", "_*", "_metadata"])
    def test_a_reserved_target_keeps_the_value(self, target):
        assert self._problem(target=target, operator="equals", value="NaN") is None

    @pytest.mark.parametrize("target", ["x", "*", "?ysql_cpu", "[_m]ysql_cpu", "mysql_cpu.x"])
    def test_a_target_that_can_name_a_threshold_refuses_it(self, target):
        assert "not a finite number" in self._problem(target=target, operator="equals",
                                                       value=float("nan"))

    @pytest.mark.parametrize("value", [80, "80", 0.5, "high", True])
    def test_a_finite_or_text_value_is_kept(self, value):
        assert self._problem(target="x", operator="equals", value=value) is None

    def test_a_huge_int_is_named_short(self):
        msg = self._problem(target="x", operator="equals", value=10 ** 400)
        assert "..." in msg and len(msg) < 300


class TestServedThresholdOperators:
    """A served threshold is a finite float (the served-values reader refuses
    anything else, #4765); the rule's value may be a number, a numeric
    string or text (a regex). Numbers compare as numbers,
    everything else against the threshold as /metrics prints it."""

    @staticmethod
    def _fail(operator, value, expected):
        return pe._failures(operator, pe.ServedThreshold((("00:00", "24:00", value),)),
                            expected)

    def test_one_of_compares_numbers_as_numbers(self):
        assert self._fail("one_of", 300.0, [300, "600"]) == []
        assert self._fail("one_of", 300.0, ["300.0"]) == []
        assert self._fail("one_of", 300.0, [600, 900]) == [("300", None)]

    def test_one_of_without_a_list_never_passes(self):
        assert self._fail("one_of", 300.0, 300) == [("300", None)]

    @pytest.mark.parametrize("value, text", [(0.5, "0.5"), (900.0, "900")])
    def test_text_operators_read_the_threshold_as_metrics_prints_it(self, value, text):
        assert self._fail("matches", value, "^" + text.replace("+", r"\+") + "$") == []
        assert self._fail("contains", value, text) == []
        assert self._fail("matches", value, "^nope$") == [(text, None)]
        assert self._fail("equals", value, text) == []
        assert self._fail("not_equals", value, text) == [(text, None)]

    def test_a_scheduled_threshold_names_the_window_that_fails(self):
        served = pe.ServedThreshold((("00:00", "08:00", 300.0), ("08:00", "24:00", 600.0)))
        assert pe._failures("one_of", served, [300]) == [("600", "08:00-24:00")]


@pytest.mark.usefixtures("da_guard_env")
def test_a_tree_the_route_generator_refuses_is_rc_2_naming_its_words(tmp_path, capsys):
    """A rule on `_routing` reads routing as the route generator resolves it.
    A tree the generator refuses (`_routing_enforced` below the conf.d root,
    #2326) has no resolved `_routing`: rc 2 with the generator's own lines,
    no rule evaluated — not every tenant reported as missing its routing."""
    (tmp_path / "team").mkdir()
    (tmp_path / "_defaults.yaml").write_text(
        "defaults:\n  mysql_connections: 80\n"
        "_policies:\n  - name: must-route\n    target: _routing\n"
        "    operator: required\n", encoding="utf-8")
    (tmp_path / "t-root.yaml").write_text(
        "tenants:\n  t-root:\n    mysql_connections: '70'\n", encoding="utf-8")
    (tmp_path / "team" / "_defaults.yaml").write_text(
        "_routing_enforced:\n  enabled: true\n  receiver:\n    type: webhook\n"
        "    url: https://noc.example.invalid/hook\n", encoding="utf-8")
    (tmp_path / "team" / "t-team.yaml").write_text(
        "tenants:\n  t-team:\n    mysql_connections: '70'\n", encoding="utf-8")
    exit_code = emit_result(pe.main(["--config-dir", str(tmp_path), "--json"]))
    captured = capsys.readouterr()
    assert exit_code == 2, captured.err
    assert captured.out == ""  # #3617: an rc-2 exit prints no document
    assert ("ERROR: the route generator refuses this tree, so `_routing` "
            "cannot be resolved:") in captured.err, captured.err
    assert "_routing_enforced" in captured.err, captured.err
    assert "must-route" not in captured.err, captured.err
