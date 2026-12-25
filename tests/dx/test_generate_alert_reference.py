"""Tests for generate_alert_reference.py — Rule Pack → ALERT-REFERENCE.md generator.

Closes the audit gap (P1-5 / 456 LOC tool was 0% covered). Targets the spine:
  - get_rule_pack_name (filename → short name)
  - pack_heading (the pack catalog's label; an unknown pack is refused)
  - extract_alerts (YAML traversal, recording-rule skip, default severity)
  - get_recommended_action (substring pattern → action dict)
  - primary_metrics (the first series name the expr's parse tree reads, #4150)
  - generate_markdown_zh / _en (smoke + frontmatter sanity)
  - load_rule_packs (file IO, glob, skip non-rule-pack files)
  - main() CLI (dry-run, --check synced + drift, --output-dir, write mode)
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

import generate_alert_reference as gar
from _lib_exitcodes import EXIT_CALLER_ERROR


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _write_pack(dir_: Path, name: str, content: dict) -> Path:
    """Write a rule pack YAML file to dir_ and return path."""
    p = dir_ / name
    p.write_text(yaml.dump(content), encoding="utf-8")
    return p


def _alert(name: str, severity: str = "warning",
           summary: str = "S", description: str = "D",
           platform_summary: str = "") -> dict:
    out = {
        "alert": name,
        "expr": "up == 0",
        "labels": {"severity": severity},
        "annotations": {"summary": summary, "description": description},
    }
    if platform_summary:
        out["annotations"]["platform_summary"] = platform_summary
    return out


# ---------------------------------------------------------------------------
# get_rule_pack_name
# ---------------------------------------------------------------------------
class TestGetRulePackName:
    def test_strips_prefix_and_suffix(self):
        assert gar.get_rule_pack_name("rule-pack-mariadb.yaml") == "mariadb"

    def test_full_path(self):
        assert gar.get_rule_pack_name("/a/b/rule-pack-postgresql.yaml") == "postgresql"

    def test_no_prefix_falls_back(self):
        # Files without rule-pack- prefix just lose .yaml suffix.
        assert gar.get_rule_pack_name("custom.yaml") == "custom"


# ---------------------------------------------------------------------------
# pack_heading
# ---------------------------------------------------------------------------
class TestPackHeading:
    def test_known_pack_is_the_catalog_label(self):
        import _lib_pack_catalog
        label = _lib_pack_catalog.load_pack_catalog()["packs"]["mariadb"]["label"]
        assert gar.pack_heading("mariadb") == f"{label} Rule Pack"

    def test_every_tenant_pack_has_a_heading(self):
        # liveness used to fall back to its bare id.
        assert gar.pack_heading("liveness") != "liveness"

    def test_unknown_pack_is_refused(self):
        with pytest.raises(ValueError, match="custom-pack"):
            gar.pack_heading("custom-pack")


# ---------------------------------------------------------------------------
# extract_alerts
# ---------------------------------------------------------------------------
class TestExtractAlerts:
    def test_no_groups_returns_empty(self):
        assert gar.extract_alerts({}) == []

    def test_single_alert(self):
        content = {"groups": [{"name": "g", "rules": [_alert("Down")]}]}
        out = gar.extract_alerts(content)
        assert len(out) == 1
        assert out[0]["name"] == "Down"
        assert out[0]["severity"] == "warning"

    def test_recording_rule_skipped(self):
        # Recording rules have no `alert` key.
        content = {"groups": [{"name": "g", "rules": [
            {"record": "job:x:rate5m", "expr": "rate(x[5m])"},
            _alert("RealAlert"),
        ]}]}
        out = gar.extract_alerts(content)
        assert len(out) == 1
        assert out[0]["name"] == "RealAlert"

    def test_severity_unknown_when_missing(self):
        content = {"groups": [{"name": "g", "rules": [
            # No `labels` block at all.
            {"alert": "Bare", "expr": "up == 0", "annotations": {}},
        ]}]}
        out = gar.extract_alerts(content)
        assert out[0]["severity"] == "unknown"

    def test_platform_summary_captured(self):
        content = {"groups": [{"name": "g", "rules": [
            _alert("DualPerspective", platform_summary="Platform-side note"),
        ]}]}
        out = gar.extract_alerts(content)
        assert out[0]["platform_summary"] == "Platform-side note"

    def test_group_without_rules_skipped(self):
        content = {"groups": [{"name": "no-rules"}]}
        assert gar.extract_alerts(content) == []

    def test_multiple_groups_flattened(self):
        content = {"groups": [
            {"name": "g1", "rules": [_alert("A1"), _alert("A2")]},
            {"name": "g2", "rules": [_alert("A3")]},
        ]}
        out = gar.extract_alerts(content)
        names = [a["name"] for a in out]
        assert names == ["A1", "A2", "A3"]


# ---------------------------------------------------------------------------
# get_recommended_action
# ---------------------------------------------------------------------------
class TestGetRecommendedAction:
    def test_pattern_match_returns_specific(self):
        out = gar.get_recommended_action("MysqlDown")
        # Should match "Down" pattern not "default".
        assert out == gar.RECOMMENDED_ACTIONS["Down"]

    def test_no_match_returns_default(self):
        out = gar.get_recommended_action("CompletelyUnknownAlert")
        assert out == gar.RECOMMENDED_ACTIONS["default"]

    @pytest.mark.parametrize("alert, pattern", [
        ("PostgreSQLHighReplicationLagCritical", "HighReplicationLagCritical"),
        ("MariaDBHighConnectionsCritical", "HighConnectionsCritical"),
        ("MariaDBHighConnections", "HighConnections"),
    ])
    def test_longest_pattern_wins(self, alert, pattern):
        # A …Critical entry extends its warning entry; both are substrings
        # and the longer one must win whatever the dict order.
        assert gar.get_recommended_action(alert) == gar.RECOMMENDED_ACTIONS[pattern]

    def test_every_pattern_is_reachable(self):
        # An entry another, earlier entry always shadows is dead data.
        for p in gar.RECOMMENDED_ACTIONS:
            if p != "default":
                assert gar.get_recommended_action(p) == gar.RECOMMENDED_ACTIONS[p], p

    def test_dict_has_zh_and_en(self):
        # Sanity: every entry must have bilingual content.
        for k, v in gar.RECOMMENDED_ACTIONS.items():
            assert "zh" in v, f"Pattern {k!r} missing zh"
            assert "en" in v, f"Pattern {k!r} missing en"
            assert v["zh"] and v["en"]


# ---------------------------------------------------------------------------
# primary_metrics — the first name Prometheus' parse tree reads (#4150)
# ---------------------------------------------------------------------------
class TestPrimaryMetrics:
    """The Related Metric column is the first series name the alert's PromQL
    ``expr`` reads, off Prometheus' parse tree — not the prose description
    (it produced "for"/"value"/"query") and not a scan of the text against a
    list of function names to skip (it went stale: ``holt_winters``)."""

    @pytest.mark.parametrize("expr, want", [
        ("", ""),
        ("db2_up == 0", "db2_up"),
        ('up{job="clickhouse"} == 0', "up"),
        ("( ( tenant:db2_connections_active:max > on(tenant) group_left "
         "tenant:alert_threshold:db2_connections_active ) )", "tenant:db2_connections_active:max"),
        ('absent(kafka_brokers{job="tenant-exporters"})', "kafka_brokers"),
        ("(time() - pg_postmaster_start_time_seconds) < 300", "pg_postmaster_start_time_seconds"),
        ("(count(max by(tenant, version, severity) "
         '(user_threshold{component="container", metric="cpu"})) or vector(0)) > 0', "user_threshold"),
        ("( rule_pack_kubernetes:pod_container_high_cpu_warning:core "
         "* on(tenant) group_left(runbook_url, owner, tier) tenant_metadata_info )",
         "rule_pack_kubernetes:pod_container_high_cpu_warning:core"),
        ("42 > 0", ""),
        ('max_over_time(rate(http_requests_total{job="api"}[5m])[30m:1m]) > 0', "http_requests_total"),
        ('env_metric{info="broken}bracket", cluster="main"} > 5', "env_metric"),
        ("sum(rate(http_errors_total[5m]))", "http_errors_total"),
        ("vector(0)[5m:1m]", ""),
        ('{__name__="tenant:x:sum"} > 0', "tenant:x:sum"),
        ('{__name__=~"tenant:.*"} > 0', ""),
        ("ClickHouseMetrics_TCPConnection > 100", "ClickHouseMetrics_TCPConnection"),
        # a label value spelling a name, a function and a keyword are none
        ('label_replace(y, "dst", "holt_winters", "src", "(.*)") > 0', "y"),
    ])
    def test_first_name_read(self, expr, want):
        assert gar.primary_metrics([expr]) == [want]

    def test_one_call_for_many(self):
        assert gar.primary_metrics(["a > 0", "sum(b)", "vector(1)"]) == ["a", "b", ""]

    def test_an_expression_the_parser_refuses_is_empty(self):
        assert gar.primary_metrics(["sum(rate(x[5m])", "ok_metric > 0"]) == ["", "ok_metric"]


# ---------------------------------------------------------------------------
# extract_alerts wires expr → metric
# ---------------------------------------------------------------------------
class TestExtractAlertsMetric:
    def test_metric_computed_from_expr(self):
        content = {"groups": [{"name": "g", "rules": [
            {"alert": "Down", "expr": "redis_up == 0",
             "labels": {"severity": "critical"}, "annotations": {}},
        ]}]}
        out = gar.extract_alerts(content)
        assert out[0]["metric"] == "redis_up"
        assert out[0]["expr"] == "redis_up == 0"

    def test_missing_expr_yields_empty_metric(self):
        content = {"groups": [{"name": "g", "rules": [
            {"alert": "Bare", "labels": {"severity": "warning"},
             "annotations": {}},
        ]}]}
        out = gar.extract_alerts(content)
        assert out[0]["metric"] == ""


# ---------------------------------------------------------------------------
# generate_markdown_zh / _en
# ---------------------------------------------------------------------------
class TestGenerateMarkdown:
    def test_zh_has_frontmatter(self):
        alerts = {"mariadb": [
            {"name": "MysqlDown", "severity": "critical",
             "summary": "S", "description": "D", "platform_summary": ""},
        ]}
        out = gar.generate_markdown_zh(alerts)
        assert out.startswith("---\n")
        assert "lang: zh" in out
        assert "MysqlDown" in out

    def test_en_has_frontmatter(self):
        alerts = {"mariadb": [
            {"name": "MysqlDown", "severity": "critical",
             "summary": "S", "description": "D", "platform_summary": ""},
        ]}
        out = gar.generate_markdown_en(alerts)
        assert out.startswith("---\n")
        assert "lang: en" in out
        assert "MysqlDown" in out

    def test_severity_rendered(self):
        alerts = {"mariadb": [
            {"name": "Critical", "severity": "critical",
             "summary": "s", "description": "d", "platform_summary": ""},
        ]}
        out = gar.generate_markdown_zh(alerts)
        # Severity appears somewhere in the rendering.
        assert "critical" in out

    def test_metric_column_rendered_from_metric_key(self):
        # The Related Metric column surfaces the precomputed `metric` value.
        alerts = {"mariadb": [
            {"name": "MariaDBDown", "severity": "critical",
             "summary": "s", "description": "d", "platform_summary": "",
             "expr": "mysql_up == 0", "metric": "mysql_up"},
        ]}
        out_zh = gar.generate_markdown_zh(alerts)
        out_en = gar.generate_markdown_en(alerts)
        assert "mysql_up" in out_zh
        assert "mysql_up" in out_en

    def test_missing_metric_key_renders_blank(self):
        # Manually-built dicts without a `metric` key must not crash.
        alerts = {"mariadb": [
            {"name": "NoMetric", "severity": "warning",
             "summary": "s", "description": "d", "platform_summary": ""},
        ]}
        out = gar.generate_markdown_zh(alerts)
        assert "NoMetric" in out

    def test_pipe_in_trigger_condition_escaped(self):
        # A Go-template trigger like `{{ $value | printf ... }}` carries a
        # literal `|` that would split the Markdown row — it must be escaped.
        alerts = {"kubernetes": [
            {"name": "PipeAlert", "severity": "warning", "summary": "s",
             "description": '{{ $value | printf "%.0f" }} thresholds declared',
             "platform_summary": "", "expr": "user_threshold",
             "metric": "user_threshold"},
        ]}
        for out in (gar.generate_markdown_zh(alerts),
                    gar.generate_markdown_en(alerts)):
            row = [ln for ln in out.splitlines() if "PipeAlert" in ln][0]
            assert "\\|" in row, "literal pipe was not escaped"
            assert "{{ $value | printf" not in row, "unescaped pipe leaked"


# ---------------------------------------------------------------------------
# _escape_table_cell
# ---------------------------------------------------------------------------
class TestEscapeTableCell:
    def test_escapes_pipe(self):
        assert gar._escape_table_cell("a | b") == "a \\| b"

    def test_flattens_newline(self):
        assert gar._escape_table_cell("a\nb") == "a b"

    def test_plain_text_unchanged(self):
        assert gar._escape_table_cell("plain text") == "plain text"

    def test_flattens_crlf(self):
        # Windows CRLF and a lone CR both flatten to a space.
        assert gar._escape_table_cell("a\r\nb") == "a b"
        assert gar._escape_table_cell("a\rb") == "a b"

    def test_escape_is_idempotent(self):
        # An already-escaped `\|` must not become `\\|` on a second pass.
        assert gar._escape_table_cell("value \\| printf") == "value \\| printf"
        assert gar._escape_table_cell("value |\nprintf") == "value \\| printf"

    def test_empty_returns_empty(self):
        assert gar._escape_table_cell("") == ""


# ---------------------------------------------------------------------------
# load_rule_packs
# ---------------------------------------------------------------------------
class TestLoadRulePacks:
    def test_loads_glob(self, tmp_path):
        _write_pack(tmp_path, "rule-pack-mariadb.yaml", {
            "groups": [{"name": "g", "rules": [_alert("A1")]}],
        })
        _write_pack(tmp_path, "rule-pack-redis.yaml", {
            "groups": [{"name": "g", "rules": [_alert("R1")]}],
        })
        out = gar.load_rule_packs(str(tmp_path))
        assert set(out.keys()) == {"mariadb", "redis"}
        assert out["mariadb"][0]["name"] == "A1"

    def test_declared_non_rule_pack_files_ignored(self, tmp_path):
        _write_pack(tmp_path, "rule-pack-mariadb.yaml", {
            "groups": [{"name": "g", "rules": [_alert("A")]}],
        })
        # The registry is declared beside the packs (RULE_PACKS.not_rule_files).
        (tmp_path / "threshold-registry.yaml").write_text("entries: []", encoding="utf-8")
        out = gar.load_rule_packs(str(tmp_path))
        assert set(out) == {"mariadb"}

    def test_undeclared_yaml_beside_the_packs_is_named(self, tmp_path, capsys):
        """#3471: the packs are the declaration's (`rule_pack_files`). A YAML
        beside them that is neither a pack nor declared used to be passed
        over by this generator's own glob; it is named, rc 2."""
        _write_pack(tmp_path, "rule-pack-mariadb.yaml", {
            "groups": [{"name": "g", "rules": [_alert("A")]}],
        })
        (tmp_path / "other-thing.yaml").write_text("groups: []", encoding="utf-8")
        with pytest.raises(SystemExit) as exc:
            gar.load_rule_packs(str(tmp_path))
        assert exc.value.code == EXIT_CALLER_ERROR
        assert "other-thing.yaml" in capsys.readouterr().err

    def test_yml_pack_is_read(self, tmp_path):
        """#3471: a `.yml` pack is a declared rule pack, no longer skipped."""
        _write_pack(tmp_path, "rule-pack-redis.yml", {
            "groups": [{"name": "g", "rules": [_alert("R1")]}],
        })
        assert set(gar.load_rule_packs(str(tmp_path))) == {"redis"}

    def test_empty_yaml_skipped(self, tmp_path):
        # An empty YAML file (yaml.safe_load returns None) should be skipped
        # without crashing.
        (tmp_path / "rule-pack-empty.yaml").write_text("", encoding="utf-8")
        out = gar.load_rule_packs(str(tmp_path))
        assert "empty" not in out

    def test_packs_without_alerts_excluded(self, tmp_path):
        # Pack with only recording rules → no alerts → excluded.
        _write_pack(tmp_path, "rule-pack-only-records.yaml", {
            "groups": [{"name": "g", "rules": [
                {"record": "job:x", "expr": "x"},
            ]}],
        })
        out = gar.load_rule_packs(str(tmp_path))
        assert "only-records" not in out

    def test_invalid_yaml_exits_caller_error(self, tmp_path, capsys):
        (tmp_path / "rule-pack-bad.yaml").write_text(
            "key: [unclosed", encoding="utf-8")
        with pytest.raises(SystemExit) as exc:
            gar.load_rule_packs(str(tmp_path))
        assert exc.value.code == EXIT_CALLER_ERROR


# ---------------------------------------------------------------------------
# main() CLI
# ---------------------------------------------------------------------------
class TestMainCLI:
    def _seed(self, tmp_path: Path) -> None:
        _write_pack(tmp_path, "rule-pack-mariadb.yaml", {
            "groups": [{"name": "g", "rules": [_alert("MysqlDown", "critical")]}],
        })

    def test_dry_run_prints_both_versions(self, tmp_path, capsys, cli_argv):
        self._seed(tmp_path)
        cli_argv("generate_alert_reference.py",
                 "--dry-run", "--output-dir", str(tmp_path))
        gar.main()
        out = capsys.readouterr().out
        assert "ALERT-REFERENCE.md (Chinese)" in out
        assert "ALERT-REFERENCE.en.md (English)" in out
        # Files NOT written in dry-run.
        assert not (tmp_path / "ALERT-REFERENCE.md").exists()

    def test_write_mode_creates_files(self, tmp_path, capsys, cli_argv):
        self._seed(tmp_path)
        cli_argv("generate_alert_reference.py",
                 "--output-dir", str(tmp_path))
        gar.main()
        zh = tmp_path / "ALERT-REFERENCE.md"
        en = tmp_path / "ALERT-REFERENCE.en.md"
        assert zh.exists()
        assert en.exists()
        assert "MysqlDown" in zh.read_text(encoding="utf-8")

    def test_check_mode_synced_returns_zero(self, tmp_path, capsys, cli_argv):
        self._seed(tmp_path)
        # First, write the canonical files so --check has something to compare.
        cli_argv("generate_alert_reference.py",
                 "--output-dir", str(tmp_path))
        gar.main()
        # Then run --check; it should be in sync.
        cli_argv("generate_alert_reference.py", "--check",
                 "--output-dir", str(tmp_path))
        with pytest.raises(SystemExit) as exc:
            gar.main()
        assert exc.value.code == 0
        out = capsys.readouterr().out
        assert "synchronized" in out

    def test_check_mode_drift_returns_one(self, tmp_path, capsys, cli_argv):
        self._seed(tmp_path)
        # Write a STALE ALERT-REFERENCE.md that doesn't match.
        (tmp_path / "ALERT-REFERENCE.md").write_text(
            "stale content\n", encoding="utf-8")
        (tmp_path / "ALERT-REFERENCE.en.md").write_text(
            "stale content\n", encoding="utf-8")
        cli_argv("generate_alert_reference.py", "--check",
                 "--output-dir", str(tmp_path))
        with pytest.raises(SystemExit) as exc:
            gar.main()
        assert exc.value.code == 1

    def test_nonexistent_dir_exits_caller_error(self, tmp_path, capsys, cli_argv):
        cli_argv("generate_alert_reference.py",
                 "--output-dir", str(tmp_path / "ghost"))
        with pytest.raises(SystemExit) as exc:
            gar.main()
        assert exc.value.code == EXIT_CALLER_ERROR
        err = capsys.readouterr().err
        assert "not a directory" in err

    def test_no_alerts_exits_caller_error(self, tmp_path, capsys, cli_argv):
        # Empty dir → no rule-pack-*.yaml files → no alerts → unusable input,
        # cannot generate → exit 2 (EXIT_CALLER_ERROR, #452).
        cli_argv("generate_alert_reference.py",
                 "--output-dir", str(tmp_path))
        with pytest.raises(SystemExit) as exc:
            gar.main()
        assert exc.value.code == EXIT_CALLER_ERROR
        err = capsys.readouterr().err
        assert "No alerts" in err


def test_a_pack_with_exporters_names_its_checked_exporter_and_flags(monkeypatch) -> None:
    """#3833: the flags the registry entry says a pack's alerts need reach the
    tenant-facing reference, from the registry — not only the pack header. A
    pack without `exporters:` (synthetic: rabbitmq's entry less that field)
    gets no note."""
    monkeypatch.setitem(gar.THRESHOLD_PACKS, "rabbitmq",
                        {k: v for k, v in gar.THRESHOLD_PACKS["rabbitmq"].items() if k != "exporters"})
    entry = gar.THRESHOLD_PACKS["postgresql"]["exporters"][0]
    assert entry["flags"], "the postgresql entry needs a flag for this test to bite"
    for lang in ("zh", "en"):
        text = "\n".join(gar.exporter_note("postgresql", lang))
        assert entry["name"] in text and entry["tag"] in text
        assert f"`{' '.join(entry['flags'])}`" in text, lang
    assert gar.exporter_note("rabbitmq", "zh") == []
    md = gar.generate_markdown_zh({"postgresql": [], "rabbitmq": []})
    section = md.split("## PostgreSQL Rule Pack", 1)[1].split("\n## ", 1)[0]
    assert "--collector.postmaster" in section
    md_en = gar.generate_markdown_en({"postgresql": [], "rabbitmq": []})
    section_en = md_en.split("## PostgreSQL Rule Pack", 1)[1].split("\n## ", 1)[0]
    assert "--collector.postmaster" in section_en


def test_an_address_flag_is_named_as_a_flag_the_tenant_sets() -> None:
    """An exporter that takes its server only as a flag (`address_flag:`) runs
    with no data without it — the reference names it like any other flag."""
    flagged = [p for p, m in gar.THRESHOLD_PACKS.items()
               if any(e.get("address_flag") for e in m.get("exporters") or [])]
    assert flagged, "no pack has an address_flag for this test to bite"
    for pack in flagged:
        for e in gar.THRESHOLD_PACKS[pack]["exporters"]:
            if e.get("address_flag"):
                assert f"`{e['address_flag']}=<伺服器位址>`" in "\n".join(gar.exporter_note(pack, "zh"))
                assert f"`{e['address_flag']}=<server address>`" in "\n".join(gar.exporter_note(pack, "en"))


def test_start_arguments_are_one_span_in_order() -> None:
    """`--` and the overrides after it are positional (clickhouse-server): the
    reference shows them as one span, in the registry's order, not a list."""
    entry = gar.THRESHOLD_PACKS["clickhouse"]["exporters"][0]
    assert entry["flags"][0] == "--"
    for lang in ("zh", "en"):
        assert f"`{' '.join(entry['flags'])}`" in "\n".join(gar.exporter_note("clickhouse", lang)), lang


# ---------------------------------------------------------------------------
# The trigger cell is never cut mid-sentence (#4533)
# ---------------------------------------------------------------------------

_REPO_RULE_PACKS = Path(__file__).resolve().parents[2] / "rule-packs"


@pytest.mark.parametrize("lang", ["en", "zh"])
def test_no_alert_in_the_reference_has_its_trigger_condition_cut(lang: str) -> None:
    """The reference's trigger cell shows the first sentence of
    ``platform_summary`` or ``description`` up to the generator's limit
    (TRIGGER_CONDITION_LIMIT): an alert whose sentence runs past it shows an
    on-call reader half a condition. Such an alert needs a
    ``platform_summary`` whose first sentence fits (#4533). Judged by the
    generator's own cut, so the limit is never restated here. An empty cell
    (neither annotation, or only whitespace before the break) is refused too.

    NOT COVERED: whether the first sentence is the whole condition. A
    qualifier the alert depends on, written after the break (`X stopped —
    while the database answers`), is cut off and not caught: that is a
    question of meaning, which no string check here answers."""
    packs = gar.load_rule_packs(str(_REPO_RULE_PACKS))
    alerts = [(pack, a) for pack, al in packs.items() for a in al]
    assert len(alerts) > 50, "the real packs were not read"
    empty = sorted(f"{pack}/{a['name']}" for pack, a in alerts
                   if not gar.trigger_condition_text(a, lang).strip())
    assert empty == [], (
        "the ALERT-REFERENCE trigger cell is empty for these: give each a description "
        f"(and description_zh) or a platform_summary (and platform_summary_zh): {empty}")
    cut = sorted(f"{pack}/{a['name']} ({'platform_summary' if a['platform_summary'] else 'description'}: "
                 f"{len(gar._trigger_source(a, lang).split(gar.TRIGGER_SENTENCE_BREAK)[0])} chars)"
                 for pack, a in alerts if gar.trigger_condition_cut(a, lang))
    assert cut == [], (
        f"the ALERT-REFERENCE trigger cell cuts these at {gar.TRIGGER_CONDITION_LIMIT} characters; "
        "give each a platform_summary (and platform_summary_zh) whose text before the first "
        f"'{gar.TRIGGER_SENTENCE_BREAK}' fits: {cut}")


_LIMIT = gar.TRIGGER_CONDITION_LIMIT
_BREAK = gar.TRIGGER_SENTENCE_BREAK


@pytest.mark.parametrize("text, cut", [
    ("x" * _LIMIT, False),
    ("x" * (_LIMIT + 1), True),
    ("x" * (_LIMIT - 10) + f" {_BREAK} " + "y" * (2 * _LIMIT), False),
])
def test_the_cut_is_the_cells_own(text: str, cut: bool) -> None:
    """trigger_condition_cut answers for exactly the text the cell shows."""
    alert = {"description": text, "platform_summary": ""}
    assert gar.trigger_condition_cut(alert) is cut
    shown = gar.trigger_condition_text(alert)
    assert (shown != text.split(gar.TRIGGER_SENTENCE_BREAK)[0]) is cut


def test_a_fitting_platform_summary_uncuts_a_long_description() -> None:
    alert = {"description": "d" * (3 * _LIMIT), "platform_summary": f"short condition {_BREAK} detail"}
    assert not gar.trigger_condition_cut(alert)
    assert gar.trigger_condition_text(alert) == "short condition "


# ---------------------------------------------------------------------------
# The Chinese reference reads the _zh annotations (#4570)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("alert, en, zh", [
    ({"platform_summary": "p", "platform_summary_zh": "甲", "description": "d", "description_zh": "乙"},
     "p", "甲"),
    ({"platform_summary": "", "description": "d", "description_zh": "乙"}, "d", "乙"),
    # no twin: the English text, as before
    ({"platform_summary": "p", "description": "d", "description_zh": "乙"}, "p", "p"),
    ({"platform_summary": "", "description": "d"}, "d", "d"),
])
def test_the_zh_cell_reads_the_twin_of_the_field_the_en_cell_reads(alert, en, zh) -> None:
    assert gar.trigger_condition_text(alert) == en
    assert gar.trigger_condition_text(alert, "zh") == zh


def test_the_zh_reference_shows_the_zh_platform_summary() -> None:
    packs = gar.load_rule_packs(str(_REPO_RULE_PACKS))
    text = gar.generate_markdown_zh(packs)
    alerts = [a for al in packs.values() for a in al if a["platform_summary_zh"]]
    assert len(alerts) > 50, "the real packs were not read"
    rows = {line.split(" | ")[0][2:]: line for line in text.splitlines() if line.startswith("| ")}
    wrong = []
    for a in alerts:
        # straight from the annotation, not through the function under test
        first = a["platform_summary_zh"].split(gar.TRIGGER_SENTENCE_BREAK)[0]
        if gar._escape_table_cell(first) not in rows.get(a["name"], ""):
            wrong.append(a["name"])
    assert wrong == [], f"the zh row does not show platform_summary_zh: {wrong}"


def test_one_exporter_checked_against_two_servers_is_one_line_naming_both() -> None:
    """The mariadb pack's two entries differ in the server only (#5164): two
    identical lines, or one that names a single server, would not say that
    MySQL 8.4 was checked."""
    entries = gar.THRESHOLD_PACKS["mariadb"]["exporters"]
    assert len(entries) == 2 and len({e["name"] for e in entries}) == 1
    for lang in ("zh", "en"):
        (line,) = [x for x in gar.exporter_note("mariadb", lang) if x]
        for e in entries:
            assert f"{e['server']['image']} {e['server']['tag']}" in line, lang


def test_the_order_the_registry_writes_keys_in_does_not_split_the_line(monkeypatch) -> None:
    first, second = gar.THRESHOLD_PACKS["mariadb"]["exporters"]
    reordered = dict(reversed(second.items()))
    monkeypatch.setitem(gar.THRESHOLD_PACKS, "mariadb",
                        {**gar.THRESHOLD_PACKS["mariadb"], "exporters": [first, reordered]})
    assert len([x for x in gar.exporter_note("mariadb", "en") if x]) == 1
