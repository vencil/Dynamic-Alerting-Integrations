"""Tests for scripts/tools/lint/check_metric_dictionary.py.

Gap 4 (TRK-007 backlog) — lint tool self-test coverage. This is the
P1 entry for `check_metric_dictionary.py`. Pattern from the playbook:
≥1 positive case (`--ci` exit 0) + ≥1 negative case (intentional
violation → caller-error) + unit-level coverage of the parsers.

Covers:
  - load_dictionary_metrics (legacy keys + maps_to values)
  - load_dictionary_golden_rules (golden_rule extraction)
  - extract_rule_pack_metrics (PromQL token scan over rule-pack YAML +
    k8s ConfigMaps), including PROMQL_KEYWORDS filtering
  - check_dictionary_coverage (stale-entry warnings)
  - main CLI: empty registry, valid registry, JSON output, CI mode
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = REPO_ROOT / "scripts" / "tools" / "lint" / "check_metric_dictionary.py"

_spec = importlib.util.spec_from_file_location("check_metric_dictionary", _SCRIPT)
mod = importlib.util.module_from_spec(_spec)
sys.modules["check_metric_dictionary"] = mod
_spec.loader.exec_module(mod)
from _lib_exitcodes import emit_result  # noqa: E402  (#3216: in-process main() → exit status)


# ============================================================
# Helpers
# ============================================================


def _write(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")


# ============================================================
# load_dictionary_metrics
# ============================================================


class TestLoadDictionaryMetrics:

    def test_missing_file_returns_empty_set(self, tmp_path):
        # Property: nonexistent path → empty set (no raise).
        assert mod.load_dictionary_metrics(tmp_path / "nope.yaml") == set()

    def test_returns_legacy_keys_and_maps_to(self, tmp_path):
        # Property: both the dict key (legacy metric) AND the
        # `maps_to:` target are surfaced.
        d = tmp_path / "metric-dict.yaml"
        _write(d,
            "old_metric_name:\n"
            "  maps_to: new_metric_name\n"
            "  rule_pack: db\n"
            "another_legacy:\n"
            "  maps_to: another_canonical\n"
            "  rule_pack: cache\n"
        )
        result = mod.load_dictionary_metrics(d)
        assert "old_metric_name" in result
        assert "new_metric_name" in result
        assert "another_legacy" in result
        assert "another_canonical" in result

    def test_entry_without_maps_to_only_yields_key(self, tmp_path):
        # Property: an entry without `maps_to` only contributes its key.
        d = tmp_path / "metric-dict.yaml"
        _write(d,
            "self_referential:\n"
            "  rule_pack: db\n"
            "  description: something\n"
        )
        result = mod.load_dictionary_metrics(d)
        assert result == {"self_referential"}

    def test_non_dict_top_level_returns_empty_set(self, tmp_path):
        # Property: malformed YAML (list at top level) → empty set.
        d = tmp_path / "metric-dict.yaml"
        _write(d, "- just_a_list\n- of_strings\n")
        assert mod.load_dictionary_metrics(d) == set()

    def test_empty_file_returns_empty_set(self, tmp_path):
        d = tmp_path / "metric-dict.yaml"
        _write(d, "")
        assert mod.load_dictionary_metrics(d) == set()


# ============================================================
# load_dictionary_golden_rules
# ============================================================


class TestLoadDictionaryGoldenRules:

    def test_missing_file_returns_empty(self, tmp_path):
        assert mod.load_dictionary_golden_rules(tmp_path / "nope.yaml") == set()

    def test_returns_golden_rule_field_only(self, tmp_path):
        d = tmp_path / "metric-dict.yaml"
        _write(d,
            "metric_a:\n"
            "  golden_rule: HighLatency\n"
            "  rule_pack: db\n"
            "metric_b:\n"
            "  golden_rule: HighErrorRate\n"
            "  maps_to: errors_total\n"
            "metric_c:\n"
            "  rule_pack: cache  # no golden_rule\n"
        )
        result = mod.load_dictionary_golden_rules(d)
        assert result == {"HighLatency", "HighErrorRate"}

    def test_non_dict_returns_empty(self, tmp_path):
        d = tmp_path / "metric-dict.yaml"
        _write(d, "- a\n- b\n")
        assert mod.load_dictionary_golden_rules(d) == set()


# ============================================================
# extract_rule_pack_metrics
# ============================================================


class TestExtractRulePackMetrics:

    def test_missing_dirs_returns_empty(self, tmp_path):
        # Property: when neither rule-pack source nor k8s dir exists,
        # the result is an empty mapping (not a raise).
        result = mod.extract_rule_pack_metrics(
            tmp_path / "nope-rule-packs",
            tmp_path / "nope-k8s",
        )
        assert result == {}

    def test_extracts_metrics_from_rule_pack(self, tmp_path):
        # Property: rule-pack-*.yaml files are parsed, metric-like
        # tokens in `expr` fields are extracted, keyed by pack name
        # (file stem with `rule-pack-` prefix stripped).
        rule_packs = tmp_path / "rule-packs"
        rule_packs.mkdir()
        _write(rule_packs / "rule-pack-db.yaml",
            "groups:\n"
            "  - name: db-rules\n"
            "    rules:\n"
            "      - alert: HighLatency\n"
            "        expr: rate(db_query_duration_seconds_total[5m])\n"
            "      - alert: ConnectionsHigh\n"
            "        expr: db_connections_active > 100\n"
        )
        result = mod.extract_rule_pack_metrics(rule_packs, tmp_path / "no-k8s")
        assert "db" in result
        # The metric names Prometheus' parse tree reads (#4150).
        assert "db_query_duration_seconds_total" in result["db"]
        assert "db_connections_active" in result["db"]
        # PromQL keywords are filtered out.
        assert "rate" not in result["db"]

    def test_every_name_read_short_and_mixed_case_included(self, tmp_path):
        # #4150: the names are the parse tree's. The old `len > 3` filter
        # dropped real metrics (`up`), and its lowercase-only regex missed
        # every mixed-case one (four ClickHouse* dictionary keys read as stale).
        rule_packs = tmp_path / "rule-packs"
        rule_packs.mkdir()
        _write(rule_packs / "rule-pack-x.yaml",
            "groups:\n"
            "  - name: x\n"
            "    rules:\n"
            "      - alert: A\n"
            '        expr: up + ab + ClickHouseMetrics_TCPConnection + on() group_left x{lbl="holt_winters"}\n'
        )
        result = mod.extract_rule_pack_metrics(rule_packs, tmp_path / "nx")
        assert result["x"] == {"up", "ab", "ClickHouseMetrics_TCPConnection", "x"}

    def test_promql_keyword_filter(self, tmp_path):
        # Property: functions, aggregations and label names are no metric
        # names — read off the parse, so no keyword list to keep (#4150).
        rule_packs = tmp_path / "rule-packs"
        rule_packs.mkdir()
        # Build an expr that mentions every common keyword.
        keywords = ["rate", "sum", "count", "histogram_quantile",
                     "tenant", "severity", "alertname"]
        # Valid PromQL (#3206: the pack is read by Prometheus' rule loader,
        # which parses the expression) that names every keyword.
        expr = ("rate(real_metric_total[5m]) + sum(real_metric_total)"
                " + count(real_metric_total) + histogram_quantile(0.9, real_metric_total)"
                " + sum by (tenant, severity, alertname) (real_metric_total)")
        _write(rule_packs / "rule-pack-x.yaml",
            f"groups:\n"
            f"  - name: x\n"
            f"    rules:\n"
            f"      - alert: A\n"
            f"        expr: '{expr}'\n"
        )
        result = mod.extract_rule_pack_metrics(rule_packs, tmp_path / "nx")
        for kw in keywords:
            assert kw not in result["x"], (
                f"keyword {kw!r} leaked into metrics: {result['x']!r}"
            )
        # The real metric is captured.
        assert "real_metric_total" in result["x"]

    def test_empty_groups_yields_empty_set(self, tmp_path):
        rule_packs = tmp_path / "rule-packs"
        rule_packs.mkdir()
        _write(rule_packs / "rule-pack-empty.yaml", "groups: []\n")
        result = mod.extract_rule_pack_metrics(rule_packs, tmp_path / "nx")
        assert result == {"empty": set()}

    def test_k8s_configmap_extraction(self, tmp_path):
        # Property: k8s ConfigMaps with embedded YAML rules are also scanned.
        k8s = tmp_path / "k8s"
        k8s.mkdir()
        _write(k8s / "configmap-rules-db.yaml",
            "kind: ConfigMap\n"
            "metadata:\n"
            "  name: rules-db\n"
            "data:\n"
            "  rules.yaml: |\n"
            "    groups:\n"
            "      - name: db\n"
            "        rules:\n"
            "          - alert: A\n"
            "            expr: db_metric_from_configmap_total > 0\n"
        )
        result = mod.extract_rule_pack_metrics(tmp_path / "no-rp", k8s)
        assert "db" in result
        assert "db_metric_from_configmap_total" in result["db"]

    def test_yml_files_are_read_and_an_undeclared_yaml_is_named(self, tmp_path):
        """#3471: both trees are the declaration's. A `.yml` pack and a
        `.yml` rules ConfigMap are read (the lint's own `*.yaml` globs
        passed them over); a YAML beside them that is neither is named."""
        import _lib_consumer_read
        rule_packs = tmp_path / "rule-packs"
        rule_packs.mkdir()
        _write(rule_packs / "rule-pack-db.yml",
            "groups:\n  - name: g\n    rules:\n"
            "      - alert: A\n        expr: db_yml_pack_metric_total > 0\n")
        k8s = tmp_path / "k8s"
        k8s.mkdir()
        _write(k8s / "configmap-rules-cm.yml",
            "apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: rules-cm\ndata:\n"
            "  rules.yml: |\n    groups:\n      - name: g\n        rules:\n"
            "          - alert: B\n            expr: cm_yml_metric_total > 0\n")
        result = mod.extract_rule_pack_metrics(rule_packs, k8s)
        assert "db_yml_pack_metric_total" in result["db"]
        assert "cm_yml_metric_total" in result["cm"]
        _write(rule_packs / "stray.yaml", "groups: []\n")
        with pytest.raises(_lib_consumer_read.SourcesUnlisted) as exc:
            mod.extract_rule_pack_metrics(rule_packs, k8s)
        assert [Path(p).name for p, _ in exc.value.files] == ["stray.yaml"]

    def test_alert_names_read_the_declared_packs_only(self, tmp_path, monkeypatch):
        """#3471: `rule_pack_alert_names` used `glob("*.yaml")` — every YAML
        in rule-packs/, a `.yml` pack not among them. It reads the declared
        packs: `.yml` included, the registry beside them declared no pack,
        anything else named."""
        import _lib_consumer_read
        rule_packs = tmp_path / "rule-packs"
        rule_packs.mkdir()
        _write(rule_packs / "rule-pack-db.yml",
            "groups:\n  - name: g\n    rules:\n      - alert: FromYml\n        expr: x > 0\n")
        _write(rule_packs / "threshold-registry.yaml", "notes: |\n  - alert: NotARule\n")
        monkeypatch.setattr(mod, "RULE_PACKS_DIR", rule_packs)
        assert mod.rule_pack_alert_names() == {"FromYml"}
        _write(rule_packs / "stray.yaml", "groups: []\n")
        with pytest.raises(_lib_consumer_read.SourcesUnlisted):
            mod.rule_pack_alert_names()

    def test_alert_names_are_the_rule_loaders(self, tmp_path, monkeypatch):
        """#4357: the names were a regex over the pack's text — a flow-mapping
        rule was missed, a quoted name kept its quotes, and `- alert:` text in
        a block scalar was taken for an alert. They are what Prometheus' rule
        loader reads."""
        rule_packs = tmp_path / "rule-packs"
        rule_packs.mkdir()
        _write(rule_packs / "rule-pack-db.yaml",
            "groups:\n- name: g\n  rules:\n  - {alert: Flow, expr: up == 0}\n"
            "  - alert: \"Quoted\"\n    expr: up == 0\n    annotations:\n"
            "      description: |\n        - alert: InBlockScalar\n")
        monkeypatch.setattr(mod, "RULE_PACKS_DIR", rule_packs)
        assert mod.rule_pack_alert_names() == {"Flow", "Quoted"}

    def test_alert_names_refuse_a_pack_the_loader_refuses(self, tmp_path, monkeypatch, capsys):
        """#4357 / #3445: a pack the rule loader refuses is no source of
        names — rc 2, the pack named, never a partial set."""
        import _lib_consumer_read
        rule_packs = tmp_path / "rule-packs"
        rule_packs.mkdir()
        _write(rule_packs / "rule-pack-db.yaml",
            "groups:\n- name: g\n  rules:\n  - alert: A\n    expr: up ==\n")
        monkeypatch.setattr(mod, "RULE_PACKS_DIR", rule_packs)
        with pytest.raises(_lib_consumer_read.RuleFilesRefused) as exc:
            mod.rule_pack_alert_names()
        assert [Path(r.path).name for r in exc.value.refused] == ["rule-pack-db.yaml"]
        dictionary = tmp_path / "metric-dictionary.yaml"
        dictionary.write_text("{}\n", encoding="utf-8")
        monkeypatch.setattr(mod, "METRIC_DICT", dictionary)
        monkeypatch.setattr(mod, "K8S_RULES_DIR", tmp_path / "no-k8s")
        monkeypatch.setattr(sys, "argv", ["check_metric_dictionary.py", "--ci"])
        with pytest.raises(SystemExit) as code:
            mod.main()
        assert code.value.code == 2
        assert "rule-pack-db.yaml" in capsys.readouterr().err

    def test_k8s_non_configmap_yaml_skipped(self, tmp_path):
        # Property: a configmap-rules-*.yaml that isn't kind=ConfigMap is skipped.
        k8s = tmp_path / "k8s"
        k8s.mkdir()
        _write(k8s / "configmap-rules-broken.yaml",
            "kind: NotAConfigMap\n"
            "data:\n"
            "  rules.yaml: |\n"
            "    groups:\n"
            "      - name: x\n"
            "        rules:\n"
            "          - expr: should_not_appear_total\n"
        )
        result = mod.extract_rule_pack_metrics(tmp_path / "no-rp", k8s)
        # Empty pack (or no pack at all) — no metrics from non-CM file.
        for metrics in result.values():
            assert "should_not_appear_total" not in metrics


# ============================================================
# check_dictionary_coverage — stale-entry warnings
# ============================================================


class TestCheckDictionaryCoverage:

    def test_no_stale_when_legacy_used(self, tmp_path, monkeypatch):
        # Property: when the legacy key IS used in some Rule Pack, no warning.
        d = tmp_path / "metric-dict.yaml"
        _write(d,
            "old_metric:\n"
            "  maps_to: new_metric\n"
            "  rule_pack: db\n"
        )
        monkeypatch.setattr(mod, "METRIC_DICT", d)
        rule_pack_metrics = {"db": {"old_metric"}}  # legacy key in use
        issues = mod.check_dictionary_coverage(
            {"old_metric", "new_metric"}, set(), rule_pack_metrics)
        assert issues == []

    def test_no_stale_when_maps_to_used(self, tmp_path, monkeypatch):
        # Property: legacy key absent but `maps_to:` target present → not stale.
        # (Migration is in progress; new name is in use, old name is the
        # bridge that the dictionary holds.)
        d = tmp_path / "metric-dict.yaml"
        _write(d,
            "old_metric:\n"
            "  maps_to: new_metric\n"
            "  rule_pack: db\n"
        )
        monkeypatch.setattr(mod, "METRIC_DICT", d)
        rule_pack_metrics = {"db": {"new_metric"}}  # only maps_to target used
        issues = mod.check_dictionary_coverage(
            {"old_metric", "new_metric"}, set(), rule_pack_metrics)
        assert issues == []

    def test_stale_when_neither_used(self, tmp_path, monkeypatch):
        # Property: when NEITHER the legacy key NOR the maps_to target
        # appears in any Rule Pack expr, the entry is stale → warning.
        d = tmp_path / "metric-dict.yaml"
        _write(d,
            "ghost_metric:\n"
            "  maps_to: also_ghost\n"
            "  rule_pack: db\n"
        )
        monkeypatch.setattr(mod, "METRIC_DICT", d)
        rule_pack_metrics = {"db": {"unrelated_metric"}}
        issues = mod.check_dictionary_coverage(
            {"ghost_metric", "also_ghost"}, set(), rule_pack_metrics)
        assert len(issues) == 1
        assert issues[0]["check"] == "stale-entry"
        assert issues[0]["severity"] == "warning"
        assert "ghost_metric" in issues[0]["message"]


# ============================================================
# main — CLI / exit codes
# ============================================================


class TestMainCLI:

    def test_missing_metric_dict_exits_zero(self, tmp_path, monkeypatch, capsys):
        # Property: when the dictionary is missing entirely, lint exits
        # 0 (with a stderr WARNING) — bootstrap-friendly behavior.
        monkeypatch.setattr(mod, "METRIC_DICT", tmp_path / "nope.yaml")
        # main() reads sys.argv; clear it to no extra args.
        monkeypatch.setattr(sys, "argv", ["check_metric_dictionary"])
        with pytest.raises(SystemExit) as exc:
            mod.main()
        assert exc.value.code == 0
        captured = capsys.readouterr()
        assert "WARNING" in captured.err
        assert "不存在" in captured.err  # zh diagnostic per the tool

    def test_clean_dictionary_exits_zero(self, tmp_path, monkeypatch, capsys):
        # Positive: every entry is in active use → exit 0. The legacy key is
        # the raw series the pack reads; maps_to is the tenant threshold key the
        # golden alert compares against (issue 1196 — maps_to appearing as a
        # bare series in an expr is not "in use").
        d = tmp_path / "metric-dict.yaml"
        _write(d,
            "old_metric:\n"
            "  maps_to: new_key\n"
            "  golden_rule: A\n"
            "  rule_pack: db\n"
        )
        monkeypatch.setattr(mod, "METRIC_DICT", d)

        rule_packs = tmp_path / "rule-packs"
        rule_packs.mkdir()
        _write(rule_packs / "rule-pack-db.yaml",
            "groups:\n  - name: db\n    rules:\n"
            "      - alert: A\n"
            "        expr: old_metric > on(tenant) tenant:alert_threshold:new_key\n"
        )
        monkeypatch.setattr(mod, "RULE_PACKS_DIR", rule_packs)
        monkeypatch.setattr(mod, "K8S_RULES_DIR", tmp_path / "no-k8s")
        monkeypatch.setattr(sys, "argv", ["check_metric_dictionary"])

        with pytest.raises(SystemExit) as exc:
            mod.main()
        assert exc.value.code == 0
        out = capsys.readouterr().out
        assert "完全一致" in out  # success line per the tool

    def test_stale_entry_warning_does_not_fail_ci(
        self, tmp_path, monkeypatch, capsys
    ):
        # Negative: a stale entry produces a WARNING (not error). Per the
        # current CI contract, --ci only fails on errors; warnings are
        # informational. (Verified by reading the tool's `if args.ci and
        # errors:` guard at the bottom of main.)
        d = tmp_path / "metric-dict.yaml"
        _write(d,
            "ghost_metric:\n"
            "  maps_to: null\n"
            "  golden_rule: A\n"
            "  rule_pack: db\n"
        )
        monkeypatch.setattr(mod, "METRIC_DICT", d)

        rule_packs = tmp_path / "rule-packs"
        rule_packs.mkdir()
        _write(rule_packs / "rule-pack-db.yaml",
            "groups:\n  - name: db\n    rules:\n"
            "      - alert: A\n"
            "        expr: completely_unrelated_metric > 0\n"
        )
        monkeypatch.setattr(mod, "RULE_PACKS_DIR", rule_packs)
        monkeypatch.setattr(mod, "K8S_RULES_DIR", tmp_path / "no-k8s")
        monkeypatch.setattr(sys, "argv", ["check_metric_dictionary", "--ci"])

        with pytest.raises(SystemExit) as exc:
            mod.main()
        # Warnings only: --ci returns 0 when there are no errors.
        assert exc.value.code == 0
        out = capsys.readouterr().out
        # Stale-entry warning is surfaced in the human-readable output.
        assert "stale-entry" in out or "ghost_metric" in out

    def test_json_output_shape(self, tmp_path, monkeypatch, capsys):
        # Property: --json emits a JSON document with expected shape.
        d = tmp_path / "metric-dict.yaml"
        _write(d,
            "old:\n"
            "  maps_to: new\n"
            "  rule_pack: db\n"
        )
        monkeypatch.setattr(mod, "METRIC_DICT", d)
        monkeypatch.setattr(mod, "RULE_PACKS_DIR", tmp_path / "no-rp")
        monkeypatch.setattr(mod, "K8S_RULES_DIR", tmp_path / "no-k8s")
        monkeypatch.setattr(sys, "argv", ["check_metric_dictionary", "--json"])

        assert emit_result(mod.main()) == 0  # #3216: run()'s step — the document goes out here
        payload = json.loads(capsys.readouterr().out)
        assert payload["check"] == "metric-dictionary"
        assert "dictionary_entries" in payload
        assert "rule_pack_metrics" in payload
        assert "rule_packs_scanned" in payload
        assert "issues" in payload
        assert "summary" in payload
        assert "errors" in payload["summary"]
        assert "warnings" in payload["summary"]


# ============================================================
# Repo registry passes its own validator (regression-style smoke test)
# ============================================================


class TestRepoRegistry:

    def test_repo_metric_dictionary_runs_clean(self, monkeypatch):
        """The shipped metric-dictionary.yaml is scanned by its own lint.

        Exit code MUST be 0. The previous form accepted `in (0, 1)` on the
        reasoning that "the tool only warns today" — but 1 is this repo's
        violation code (dev-rule #13: 0 ok / 1 violation / 2 caller error), so
        accepting it made the only live-repo assertion pass whether or not the
        gate was red. That is the shape this file exists to prevent: an
        assertion that cannot distinguish clean from broken guards nothing.

        Warnings do NOT affect the exit code, so a warn-only scan still exits
        0 and this stays green — verified against the shipped tree, which
        reports warnings and exits 0.
        """
        monkeypatch.setattr(sys, "argv", ["check_metric_dictionary"])
        with pytest.raises(SystemExit) as exc:
            mod.main()
        assert exc.value.code == 0, (
            f"exit code {exc.value.code} from repo scan "
            "(1 = violation, 2 = caller error; both must fail this test)"
        )


# ── maps_to 是租戶閾值 key、golden_rule 是真的告警（issue 1196）──────
#
# migrate 把 maps_to 當成「請設定這個閾值」告訴使用者，把 golden_rule 當成
# 「改用這條黃金標準」並因此不產出 custom_ 規則。先前 13 個 maps_to 沒有任何
# rule pack 讀、10 個 golden_rule 不是存在的告警名，而這支 lint 只發警告
# （--ci 也回 0），而且它比對 maps_to 的方式（當成 expr 裡的 token）永遠
# 命中不了 `tenant:alert_threshold:<key>`。

def _alerts_index():
    return {"PodContainerHighCPU": {"container_cpu"}, "Fixed": set()}


def _contract(entries):
    readers = {}
    for alert, keys in _alerts_index().items():
        for k in keys:
            readers.setdefault(k, []).append(alert)
    return mod.check_dictionary_contract(
        entries, set(_alerts_index()), lambda k: tuple(readers.get(k, ())))


def test_contract_accepts_a_consistent_entry():
    assert _contract({"x": {"maps_to": "container_cpu",
                            "golden_rule": "PodContainerHighCPU"}}) == []


def test_contract_accepts_null_maps_to_for_a_fixed_rule():
    assert _contract({"x": {"maps_to": None, "golden_rule": "Fixed"}}) == []


@pytest.mark.parametrize("entry,check", [
    ({"maps_to": "nobody_reads_me", "golden_rule": "Fixed"}, "unread-key"),
    ({"maps_to": None, "golden_rule": "NoSuchAlert"}, "missing-golden-rule"),
    ({"maps_to": "container_cpu", "golden_rule": "Fixed"}, "golden-rule-ignores-key"),
    # #4451: migrate acts only through golden_rule — an entry without one is
    # reference text, reported once (not also as an unread maps_to)
    ({"maps_to": None, "golden_rule": None}, "no-golden-rule"),
    ({"maps_to": "nobody_reads_me"}, "no-golden-rule"),
])
def test_contract_flags_each_inconsistency_as_error(entry, check):
    issues = _contract({"x": entry})
    assert [(i["check"], i["severity"]) for i in issues] == [(check, "error")]


def test_contract_skips_malformed_shapes_but_still_checks_the_rest():
    """形狀錯的字典或條目交給結構檢查，契約檢查不崩；同一份裡其他條目照查。"""
    assert _contract(["not", "a", "dict"]) == []
    issues = _contract({"bad": "not-an-entry",
                        "x": {"maps_to": "nobody_reads_me", "golden_rule": "Fixed"}})
    assert [(i["metric"], i["check"]) for i in issues] == [("x", "unread-key")]


def test_the_real_dictionary_honours_the_contract():
    import yaml as _yaml
    data = _yaml.safe_load(mod.METRIC_DICT.read_text(encoding="utf-8"))
    issues = mod.check_dictionary_contract(data, mod.rule_pack_alert_names(),
                                           mod.alerts_reading_key)
    assert issues == [], [i["message"] for i in issues]


def test_an_unknown_rule_pack_is_an_error():
    """#4451: a misspelt rule_pack files the entry under no pack — no exporter
    capture would ever check its key."""
    issues = mod.check_rule_pack_names(
        {"a": {"rule_pack": "mariadb"}, "b": {"rule_pack": "mysql"}, "c": {}, "bad": "x"},
        {"mariadb"})
    assert [(i["metric"], i["check"], i["severity"]) for i in issues] == [
        ("b", "unknown-rule-pack", "error"), ("c", "unknown-rule-pack", "error")]


def test_the_real_dictionary_names_only_existing_rule_packs():
    import yaml as _yaml
    data = _yaml.safe_load(mod.METRIC_DICT.read_text(encoding="utf-8"))
    packs = mod.extract_rule_pack_metrics(mod.RULE_PACKS_DIR, mod.K8S_RULES_DIR)
    assert mod.check_rule_pack_names(data, set(packs)) == []


def test_ci_exits_1_on_a_contract_error(tmp_path, monkeypatch):
    bad = tmp_path / "metric-dictionary.yaml"
    bad.write_text("m:\n  maps_to: nobody_reads_me\n  golden_rule: null\n"
                   "  rule_pack: x\n", encoding="utf-8")
    monkeypatch.setattr(mod, "METRIC_DICT", bad)
    monkeypatch.setattr(sys, "argv", ["check_metric_dictionary.py", "--ci"])
    with pytest.raises(SystemExit) as exc:
        mod.main()
    assert exc.value.code == 1
