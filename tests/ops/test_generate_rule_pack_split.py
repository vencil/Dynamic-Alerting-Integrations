"""Tests for generate_rule_pack_split.py — edge/central rule pack splitter.

Audit flagged 0% coverage. This is a release-artifact tool: it splits
Rule Packs into Federation Scenario B (edge cluster: Part 1 metric
normalisation; central cluster: Parts 2+3 threshold + alerting). A
regression at release time would silently emit malformed CRDs.

Tests cover all pure helpers + process_rule_packs orchestrator + main()
CLI exit codes. No real Kubernetes / cluster contact — every external
dep is monkeypatched.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest


import generate_rule_pack_split as grps  # noqa: E402


def _exporter_tenant_families() -> list:
    """threshold-exporter's families whose labels (read off its Go source,
    metric_labels.json) name `tenant` or are built at run time (#4533): the
    platform-config inputs, never a hand list."""
    ms = grps._lib_metric_sources
    out = [n for n, e in ms.declared_labels()[ms.THRESHOLD_EXPORTER_CHART].items()
           if e["labels"] is None or ms.TENANT_LABEL in e["labels"]]
    assert out, "metric_labels.json lists no tenant-labelled threshold-exporter family"
    return out
from _lib_exitcodes import CallerError, emit_result, exit_on_crash  # noqa: E402  (#3216: in-process main() → exit status)


def _exit_code(main, *args):
    """`main()`'s exit the way `run()` ends it (#3216): a returned Report's
    document is written and its status is the code, a `SystemExit` gives
    its own, and a `CallerError` (#3617: a run that answered nothing) is the
    caller-error code with its line on stderr and stdout empty."""
    try:
        return emit_result(main(*args))
    except SystemExit as exc:
        return exc.code
    except CallerError as exc:
        try:
            exit_on_crash(exc)
        except SystemExit as done:
            return done.code


# ---------------------------------------------------------------------------
# i18n helpers — light coverage
# ---------------------------------------------------------------------------
class TestI18n:
    def test_t_picks_branch_by_da_lang(self, monkeypatch):
        # `t` is `_lib_i18n.i18n_text`: it reads DA_LANG at call time.
        monkeypatch.setenv("DA_LANG", "zh")
        assert grps.t("中文", "english") == "中文"
        monkeypatch.setenv("DA_LANG", "en")
        assert grps.t("中文", "english") == "english"


_BLOCK_PYYAML = """\
import runpy, sys
class _NoPyYAML:
    def find_spec(self, name, path=None, target=None):
        if name == "yaml" or name.startswith("yaml."):
            raise ImportError("PyYAML blocked for this test")
sys.meta_path.insert(0, _NoPyYAML())
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


def _run_without_pyyaml(tmp_path, *args):
    """The tool as a run without PyYAML sees it: `yaml` unimportable."""
    import subprocess
    repo = Path(__file__).resolve().parents[2]
    tool = repo / "scripts" / "tools" / "ops" / "generate_rule_pack_split.py"
    return subprocess.run(
        [sys.executable, "-I", "-c", _BLOCK_PYYAML, str(tool),
         "--rule-packs-dir", str(repo / "rule-packs"), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        cwd=tmp_path, timeout=120)


# ---------------------------------------------------------------------------
# _safe_write — file write
# ---------------------------------------------------------------------------
class TestSafeWrite:
    def test_the_no_lib_fallback_is_gone_because_it_was_unreachable(
            self, tmp_path, monkeypatch):
        """#1789: `_safe_write`'s `else: Path(path).write_text(...)` arm was
        deleted, and this pins the REASON rather than the deletion.

        The arm ran only when the shared writer was missing, which could only
        happen when PyYAML is missing (the one non-stdlib import behind the
        `_lib_*` writers was `_lib_io`'s bare `import yaml`). PyYAML missing also
        makes this module's own `yaml` None, and `load_rule_pack` raises
        before either `_safe_write` call site (both downstream of it) runs.
        So the arm was an unguarded raw sink no run could ever reach.
        """
        monkeypatch.setattr(grps, "yaml", None)
        with pytest.raises(RuntimeError, match="YAML"):
            grps.load_rule_pack(str(tmp_path / "anything.yaml"))

    def test_the_no_pyyaml_run_speaks_da_lang(self, tmp_path, monkeypatch):
        """The language comes from `_lib_i18n` (standard library only), so a
        run without PyYAML answers in DA_LANG. It used to come through
        the shared-lib facade (retired by #5021), which needs PyYAML, and every message fell back to
        English."""
        monkeypatch.setenv("DA_LANG", "zh")
        missing = tmp_path / "no-such-dir"
        proc = _run_without_pyyaml(tmp_path, "--rule-packs-dir", str(missing))
        assert proc.returncode == 2, proc.stderr
        assert "不存在" in proc.stderr, proc.stderr

    def test_the_no_pyyaml_run_refuses_an_unusable_output_dir_naming_the_flag(
            self, tmp_path):
        """#3981: `_safe_mkdir` runs before any rule pack is parsed, so the
        no-PyYAML run reaches it. Its writers come from `_lib_output`
        (standard library only), so a file where `--output-dir` should be is
        one line naming the flag there too — it was a raw `NotADirectoryError`
        traceback reported as an internal error."""
        blocker = tmp_path / "afile"
        blocker.write_text("", encoding="utf-8")
        proc = _run_without_pyyaml(tmp_path, "--output-dir", str(blocker / "out"))
        assert proc.returncode == 2, proc.stderr
        assert "--output-dir" in proc.stderr
        assert "Traceback" not in proc.stderr
        assert "internal error" not in proc.stderr

    @pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
    def test_the_no_pyyaml_run_writes_its_report_through_the_operator_entry(
            self, tmp_path):
        """#3981: every pack is an error without PyYAML, and the report is
        still written — through the operator entry (0600), not the raw
        `open` (0644 under the usual umask) it used to fall back to."""
        out = tmp_path / "out"
        proc = _run_without_pyyaml(tmp_path, "--output-dir", str(out))
        assert proc.returncode == 2, proc.stderr
        report = out / "validation-report.json"
        assert oct(report.stat().st_mode & 0o777) == oct(0o600)
        assert "YAML module not available" in report.read_text(encoding="utf-8")

    def test_uses_shared_writer_when_available(self, tmp_path, monkeypatch):
        """#1641: the shared writer is the _or_die form and is told which
        flag the path came from, so an unusable --output-dir is rc=2."""
        called = {}

        def fake_writer(path, content, *, flag=None):
            called["path"] = path
            called["content"] = content
            called["flag"] = flag
            Path(path).write_text(content, encoding="utf-8")

        monkeypatch.setattr(grps, "write_operator_output_or_die", fake_writer)
        f = tmp_path / "out.yaml"
        grps._safe_write(str(f), "groups: []\n")
        assert called["path"] == str(f)
        assert called["content"] == "groups: []\n"
        assert called["flag"] == "--output-dir"


# ---------------------------------------------------------------------------
# metrics_read — off Prometheus' parse tree (#4219)
# ---------------------------------------------------------------------------
class TestMetricsRead:
    def test_no_expression_reads_nothing(self):
        assert grps.metrics_read([]) == set()

    def test_reads_every_selector_of_every_expression(self):
        exprs = ['sum(rate(http_requests_total{tenant="t"}[5m])) by (tenant)',
                 "metric_a \n or \n metric_b \n and on(x) metric_c offset 90s > bool 1"]
        assert grps.metrics_read(exprs) == {
            "http_requests_total", "metric_a", "metric_b", "metric_c"}

    def test_reads_what_a_name_scan_missed(self):
        # A capitalised name, a metric right before a comma or `)`, and a
        # `__name__` matcher are reads; a string or a label is not.
        exprs = ['ClickHouseMetrics_TCPConnection > 0',
                 'label_replace(rabbitmq_node_mem_alarm, "a", "kube_pod_info", "", "")',
                 '(time() - foo_seconds)',
                 '{__name__="bar_total"} unless on(Region) ALERTS']
        assert grps.metrics_read(exprs) == {
            "ClickHouseMetrics_TCPConnection", "rabbitmq_node_mem_alarm",
            "foo_seconds", "bar_total", "ALERTS"}

    def test_an_expression_the_parser_refuses_raises_naming_it(self):
        with pytest.raises(grps._lib_consumer_read.InputRefused, match=r"sum\(rate\(x"):
            grps.metrics_read(["up", "sum(rate(x[5m])"])


# ---------------------------------------------------------------------------
# extract_recording_outputs — pure
# ---------------------------------------------------------------------------
class TestExtractRecordingOutputs:
    def test_empty_rules_returns_empty(self):
        assert grps.extract_recording_outputs([]) == set()

    def test_picks_record_field_only(self):
        rules = [
            {"record": "metric_a", "expr": "x"},
            {"alert": "X", "expr": "y"},  # alerting rule, skipped
            {"record": "metric_b", "expr": "z"},
        ]
        assert grps.extract_recording_outputs(rules) == {"metric_a", "metric_b"}


# ---------------------------------------------------------------------------
# validate_central_references_edge — pure
# ---------------------------------------------------------------------------
class TestValidateCentralReferencesEdge:
    def test_valid_when_edge_covers_central(self):
        is_valid, missing = grps.validate_central_references_edge(
            edge_outputs={"a", "b", "c"},
            central_inputs={"a", "b"},
            filename="rule-pack-x.yaml",
        )
        assert is_valid is True
        assert missing == []

    def test_invalid_when_central_references_missing_metric(self):
        is_valid, missing = grps.validate_central_references_edge(
            edge_outputs={"a"},
            central_inputs={"a", "b", "c"},
            filename="rule-pack-x.yaml",
        )
        assert is_valid is False
        assert missing == ["b", "c"]  # sorted

    def test_empty_inputs_means_valid(self):
        is_valid, missing = grps.validate_central_references_edge(
            edge_outputs=set(), central_inputs=set(), filename="x.yaml",
        )
        assert is_valid is True

    def test_central_recording_output_covers_own_reference(self):
        # Defect ii-a: a metric produced by a CENTRAL recording rule and
        # consumed by that same bundle's alert is available — not "missing in
        # edge". Here the tenant_version:* threshold is a central output.
        is_valid, missing = grps.validate_central_references_edge(
            edge_outputs={"tenant:pod_weakest_cpu_percent:max"},
            central_inputs={
                "tenant:pod_weakest_cpu_percent:max",
                "tenant_version:alert_threshold:container_cpu",
            },
            filename="rule-pack-kubernetes.yaml",
            central_outputs={"tenant_version:alert_threshold:container_cpu"},
        )
        assert is_valid is True
        assert missing == []

    def test_federated_external_inputs_excused(self):
        # Defect ii-b (federation match[]={tenant!=""}): tenant-labeled series are
        # federated so a central rule may read them — liveness up/*_up, platform-
        # injected config, AND per-tenant db-exporter raw (mysql_global_* /
        # kafka_brokers / mongodb_* / rabbitmq_* — every *Down/*NoPrimary alert
        # relies on these).
        is_valid, missing = grps.validate_central_references_edge(
            edge_outputs=set(),
            central_inputs={
                "up", "mysql_up", "oracledb_up",
                "kafka_brokers", "mysql_global_status_uptime",
                "mongodb_rs_members_state", "rabbitmq_identity_info",
            } | set(_exporter_tenant_families()),
            filename="rule-pack-x.yaml",
        )
        assert is_valid is True
        assert missing == []

    def test_raw_kube_on_central_flagged(self):
        # ONLY cluster-level kube-state-metrics/kubelet raw is namespace-labeled
        # (not tenant-labeled) → not federated → a central reference to it is a
        # genuine topology bug. Per-tenant exporter raw stays excused (above).
        is_valid, missing = grps.validate_central_references_edge(
            edge_outputs=set(),
            central_inputs={"kube_pod_info", "kubelet_volume_stats_available_bytes"},
            filename="rule-pack-x.yaml",
        )
        assert is_valid is False
        assert missing == ["kube_pod_info", "kubelet_volume_stats_available_bytes"]

    def test_bare_dangling_reference_still_caught(self):
        # The allowlist stays NARROW: a bare reference that matches no external
        # pattern (typo / lost recording group) is still a genuine dangling ref.
        is_valid, missing = grps.validate_central_references_edge(
            edge_outputs={"only_metric"},
            central_inputs={"only_metric", "missing_metric"},
            filename="rule-pack-x.yaml",
        )
        assert is_valid is False
        assert missing == ["missing_metric"]

    def test_recording_namespace_metric_never_treated_as_external(self):
        # Colon (recording-namespace) metrics must always be pipeline-produced,
        # so a dropped recording group is still caught (defect iii guard) — a
        # `tenant:` metric produced by nobody is flagged even though it shares a
        # prefix family with injected metrics.
        is_valid, missing = grps.validate_central_references_edge(
            edge_outputs=set(),
            central_inputs={"tenant:container_waiting_reason:count"},
            filename="rule-pack-kubernetes.yaml",
        )
        assert is_valid is False
        assert missing == ["tenant:container_waiting_reason:count"]


class TestIsExternalPipelineInput:
    def test_liveness_metrics_external(self):
        assert grps._is_external_pipeline_input("up") is True
        # Each family's own liveness gauge is excused by its FAMILY PREFIX, not
        # by the name ending in `_up` (TRK-353 / #1250).
        assert grps._is_external_pipeline_input("mysql_up") is True
        assert grps._is_external_pipeline_input("oracledb_up") is True

    def test_platform_gauge_ending_in_up_is_not_external(self):
        """TRK-353 / #1250: a `*_up` suffix is not provenance evidence.

        `federation_revocation_channel_up` is a zero-label PLATFORM gauge from
        the federation-reconciler Deployment — not a per-tenant exporter, so it
        is not tenant-labeled and not federated. The removed suffix shortcut
        excused it (and any future platform gauge whose name ends in `_up`).
        """
        for m in ("federation_revocation_channel_up",
                  "some_future_platform_component_up"):
            assert grps._is_external_pipeline_input(m) is False, m

    def test_liveness_excuse_is_reachable_only_through_the_family_ssot(self):
        """Mutation pin: the excuse must come from _FEDERATED_EXPORTER_PREFIXES.

        Registering a new family in the shared SSOT is what admits its raws —
        including its `_up` gauge. Drop the family and the gauge stops being
        excused, which is exactly the property a name-suffix rule destroyed.
        """
        assert grps.is_federated_exporter_metric("mysql_up") is True
        assert grps.is_federated_exporter_metric("nosuchexporter_up") is False
        assert grps._is_external_pipeline_input("nosuchexporter_up") is False

    def test_the_series_prometheus_writes_are_available_on_central(self):
        """#4219: the alert series are read now (a capitalised name was
        skipped); central's own Prometheus writes them, as it does `up`."""
        for m in ("up", "ALERTS", "ALERTS_FOR_STATE"):
            assert grps._is_external_pipeline_input(m) is True, m

    def test_platform_config_metrics_are_read_off_the_exporters_source(self):
        """#4533: input 1 is every family threshold-exporter's Go source
        declares with `tenant` (or a run-time label set), no hand list: each
        such family is external, each family it declares without `tenant`
        is not (it is not federated), and a `user_*` name it does not serve
        — a typo — is no longer excused by its prefix."""
        ms = grps._lib_metric_sources
        families = ms.declared_labels()[ms.THRESHOLD_EXPORTER_CHART]
        with_tenant = _exporter_tenant_families()
        without = [n for n in families if n not in with_tenant]
        assert with_tenant and without
        for m in with_tenant:
            assert grps._is_external_pipeline_input(m) is True, m
        for m in without:
            assert grps._is_external_pipeline_input(m) is False, m
        assert grps._is_external_pipeline_input("user_threshhold") is False

    def test_per_tenant_exporter_raw_external(self):
        # Per-tenant exporters are tenant-labeled → federated → excused.
        for m in ("mysql_global_status_uptime", "mongodb_up", "kafka_brokers",
                  "rabbitmq_identity_info", "pg_stat_database_deadlocks",
                  "redis_up", "db2_up", "ClickHouseAsyncMetrics_ReplicasMaxQueueSize"):
            assert grps._is_external_pipeline_input(m) is True, m

    def test_a_name_no_exporter_kind_writes_is_not_external(self):
        """#4270: the prefixes are the registry's `metric_prefixes`. The hand
        copy had `clickhouse_`, which no ClickHouse metric is named."""
        assert grps._is_external_pipeline_input("clickhouse_replication_queue") is False

    def test_cluster_ksm_raw_not_external(self):
        # kube-state-metrics / kubelet raw is namespace-labeled → NOT federated
        # → NOT external (the only raw families the validator flags on central).
        for m in ("kube_pod_info", "kube_pod_labels", "kube_pod_status_phase",
                  "kubelet_volume_stats_available_bytes",
                  "kubelet_volume_stats_capacity_bytes"):
            assert grps._is_external_pipeline_input(m) is False, m

    def test_recording_namespace_not_external(self):
        for m in ("tenant:container_cpu_percent:by_container",
                  "tenant_version:alert_threshold:container_cpu",
                  "rule_pack_kubernetes:node_not_ready:core"):
            assert grps._is_external_pipeline_input(m) is False, m

    def test_bare_dangling_not_external(self):
        assert grps._is_external_pipeline_input("missing_metric") is False
        assert grps._is_external_pipeline_input("only_metric") is False


class TestEdgeCentralInputs:
    """The other direction: a series only threshold-exporter serves (it runs
    on central) that an edge rule reads must be federated to the edge, so the
    split names it. Exporter raw, kube-state-metrics raw and recordings are
    not in that list."""

    @staticmethod
    def _groups(*exprs):
        return [{"name": "x-normalization",
                 "rules": [{"record": f"r{i}", "expr": e} for i, e in enumerate(exprs)]}]

    def test_threshold_exporter_series_read_on_the_edge_are_listed_sorted(self):
        groups = self._groups(
            'max by(tenant) (last_over_time(tenant_metadata_info[5m]))',
            'sum by(namespace) (kube_pod_info) and on(tenant) user_threshold',
            'mysql_global_status_uptime and on(namespace) tenant:namespace_declared:info',
        )
        assert grps.edge_central_inputs(groups) == ["tenant_metadata_info", "user_threshold"]

    def test_an_edge_reading_only_local_series_needs_nothing(self):
        groups = self._groups(
            'sum by(namespace) (rate(container_cpu_usage_seconds_total[5m]))',
            'kube_pod_info and on(namespace) tenant:namespace_declared:info',
        )
        assert grps.edge_central_inputs(groups) == []


# ---------------------------------------------------------------------------
# split_rule_pack — pure
# ---------------------------------------------------------------------------
class TestSplitRulePack:
    def test_normalization_goes_to_edge(self):
        groups = [{"name": "mysql-normalization", "rules": []}]
        edge, central = grps.split_rule_pack(groups)
        assert len(edge) == 1
        assert central == []

    def test_threshold_normalization_goes_to_central(self):
        groups = [{"name": "mysql-threshold-normalization", "rules": []}]
        edge, central = grps.split_rule_pack(groups)
        # NOTE: -threshold-normalization ends with both -normalization
        # AND -threshold-normalization. The check order in the source
        # tests -threshold-normalization first → goes to central.
        assert edge == []
        assert len(central) == 1

    def test_alerts_goes_to_central(self):
        groups = [{"name": "mysql-alerts", "rules": []}]
        edge, central = grps.split_rule_pack(groups)
        assert edge == []
        assert len(central) == 1

    def test_unknown_suffix_routed_per_rule_not_dropped(self):
        # Defect iii: non-suffix groups are NO LONGER silently dropped. They are
        # routed PER RULE by data-locality — alerting rule → central, recording
        # rule → edge.
        alert_group = {"name": "weird-alerts-x",
                       "rules": [{"alert": "A", "expr": "x > 0"}]}
        record_group = {"name": "weird-state-matching",
                        "rules": [{"record": "tenant:foo:count", "expr": "x"}]}
        edge, central = grps.split_rule_pack([alert_group, record_group])
        assert alert_group in central
        assert record_group in edge

    def test_the_compiled_info_series_goes_to_central_where_it_is_read(self):
        """#5097: CustomAlertRulesNotLoaded (platform pack, central) reads
        custom_recipe_info, which carries no `tenant`: recorded on an edge it
        never reaches central and every custom alert reads as not loaded."""
        info = {"name": "custom-alerts-info",
                "rules": [{"record": "custom_recipe_info", "expr": "vector(1)"}]}
        edge, central = grps.split_rule_pack([info])
        assert edge == []
        assert central == [info]

    def test_empty_non_suffix_group_preserved_not_dropped(self):
        # CodeRabbit #1171: an EMPTY non-suffix group has no rules to route, but
        # suffix groups preserve empty groups whole — so the per-rule branch must
        # preserve it too (on edge), keeping the "nothing dropped" invariant
        # symmetric. Guards a future empty non-suffix group from silently
        # vanishing.
        empty = {"name": "weird-empty", "rules": []}
        missing_rules = {"name": "weird-no-rules-key"}
        edge, central = grps.split_rule_pack([empty, missing_rules])
        edge_names = {g["name"] for g in edge}
        central_names = {g["name"] for g in central}
        assert "weird-empty" in edge_names
        assert "weird-no-rules-key" in edge_names
        # every input group appears exactly once, nowhere duplicated
        assert "weird-empty" not in central_names
        assert "weird-no-rules-key" not in central_names

    def test_mixed_non_suffix_group_split_across_planes(self):
        # A MIXED non-suffix group (raw-reading recordings + an alert over their
        # :core output, e.g. kubernetes-node-health) is split: recordings → edge,
        # alert → central (both carry the same group name). This is a CORRECTNESS
        # fix — sending the whole group to central would make the recordings
        # (reading namespace-labeled raw kube) produce nothing there → the alert
        # never fires.
        mixed = {
            "name": "node-health",
            "rules": [
                {"record": "tenant:node_owner:info", "expr": "kube_pod_info"},
                {"record": "rule_pack_x:node_not_ready:core",
                 "expr": "tenant:node_owner:info and kube_node_status_condition"},
                {"alert": "NodeNotReady",
                 "expr": "rule_pack_x:node_not_ready:core * tenant_metadata_info"},
            ],
        }
        edge, central = grps.split_rule_pack([mixed])
        assert len(edge) == 1 and len(central) == 1
        edge_records = [r.get("record") for r in edge[0]["rules"]]
        central_alerts = [r.get("alert") for r in central[0]["rules"]]
        assert edge_records == ["tenant:node_owner:info",
                                "rule_pack_x:node_not_ready:core"]
        assert central_alerts == ["NodeNotReady"]

    def test_an_absence_is_judged_on_central(self):
        """Each edge records whether its cluster has a sample; the threshold and
        the verdict go to central, where every cluster's answer arrives."""
        rid, other = "absence__hb__absent__w10m__for1m", "rate__m__gt__w5m__for1m"

        def rec(name):
            return {"record": name, "expr": "vector(1)"}
        kept = [f"custom:present:{rid}", f"custom:threshold:{other}", f"custom:{other}:warning:core"]
        moved = [f"custom:threshold:{rid}", f"custom:{rid}:warning:core", f"custom:{rid}:critical:core"]
        edge, central = grps.split_rule_pack([
            {"name": "custom-alerts-normalization", "interval": "15s",
             "rules": [rec(n) for n in (moved[0], kept[0], *moved[1:], *kept[1:])]}])
        assert [r["record"] for g in edge for r in g["rules"]] == kept
        assert [r["record"] for g in central for r in g["rules"]] == moved
        assert central[0]["interval"] == "15s"

    def test_an_absence_compiled_before_the_split_record_is_warned_about(self, tmp_path):
        packs = tmp_path / "packs"
        packs.mkdir()
        core = "custom:absence__hb__absent__w10m__for1m:critical:core"
        (packs / "rule-pack-custom-alerts.yaml").write_text(
            "groups:\n- name: custom-alerts-normalization\n  rules:\n"
            f"  - {{record: '{core}', expr: 'vector(1)'}}\n", encoding="utf-8")
        report = grps.process_rule_packs(str(packs), str(tmp_path / "out"), dry_run=True)
        assert any(core in w for w in report["warnings"]), report["warnings"]

    @pytest.mark.parametrize("severity, warned", [("", True), (", severity: warning", False)])
    def test_an_info_series_without_severity_is_warned_about(self, tmp_path, severity, warned):
        """#5097: central's alert matches on severity, so a pack compiled
        before it was recorded reads as not loaded, every shape of it."""
        packs = tmp_path / "packs"
        packs.mkdir()
        (packs / "rule-pack-custom-alerts.yaml").write_text(
            "groups:\n- name: custom-alerts-info\n  rules:\n"
            "  - {record: custom_recipe_info, expr: 'vector(1)', "
            f"labels: {{recipe_id: r{severity}}}}}\n", encoding="utf-8")
        report = grps.process_rule_packs(str(packs), str(tmp_path / "out"), dry_run=True)
        assert any("CustomAlertRulesNotLoaded" in w for w in report["warnings"]) is warned, report["warnings"]

    def test_group_follows_suffix_predicate(self):
        # Drives the fail-loud routing WARN.
        assert grps._group_follows_suffix("x-alerts") is True
        assert grps._group_follows_suffix("x-normalization") is True
        assert grps._group_follows_suffix("x-threshold-normalization") is True
        assert grps._group_follows_suffix("kubernetes-state-matching") is False
        assert grps._group_follows_suffix("node-health") is False

    def test_mixed_pack_distributes_correctly(self):
        groups = [
            {"name": "mysql-normalization", "rules": [{"record": "m"}]},
            {"name": "mysql-threshold-normalization", "rules": [{"record": "t"}]},
            {"name": "mysql-alerts", "rules": [{"alert": "A"}]},
            {"name": "sidecar-recording",  # no suffix, recording-only → edge
             "rules": [{"record": "custom_info"}]},
        ]
        edge, central = grps.split_rule_pack(groups)
        # sidecar-recording lands on edge instead of being dropped.
        assert len(edge) == 2
        assert len(central) == 2


# ---------------------------------------------------------------------------
# to_prometheus_rule_crd — CRD shape
# ---------------------------------------------------------------------------
class TestToPrometheusRuleCrd:
    def test_basic_shape(self):
        groups = [{"name": "x", "rules": []}]
        crd = grps.to_prometheus_rule_crd(
            groups, "rule-pack-clickhouse.yaml", namespace="monitoring",
        )
        assert crd["apiVersion"] == "monitoring.coreos.com/v1"
        assert crd["kind"] == "PrometheusRule"
        assert crd["metadata"]["name"] == "rule-pack-clickhouse"
        assert crd["metadata"]["namespace"] == "monitoring"
        assert crd["metadata"]["labels"]["prometheus"] == "kube-prometheus"
        assert crd["metadata"]["labels"]["release"] == "kube-prometheus-stack"  # #3427
        assert crd["spec"]["groups"] == groups

    def test_custom_namespace(self):
        crd = grps.to_prometheus_rule_crd(
            [], "rule-pack-x.yaml", namespace="custom-ns",
        )
        assert crd["metadata"]["namespace"] == "custom-ns"

    def test_metadata_name_strips_yaml_suffix_only(self):
        # Path.stem strips final extension.
        crd = grps.to_prometheus_rule_crd([], "edge-rule-pack-x.yaml")
        assert crd["metadata"]["name"] == "edge-rule-pack-x"


# ---------------------------------------------------------------------------
# load_rule_pack — YAML IO
# ---------------------------------------------------------------------------
class TestLoadRulePack:
    def test_loads_valid_yaml(self, tmp_path):
        f = tmp_path / "pack.yaml"
        f.write_text("groups:\n  - name: x\n    rules: []\n", encoding="utf-8")
        data = grps.load_rule_pack(str(f))
        assert data == {"groups": [{"name": "x", "rules": []}]}

    def test_empty_file_returns_empty_dict(self, tmp_path):
        f = tmp_path / "empty.yaml"
        f.write_text("", encoding="utf-8")
        assert grps.load_rule_pack(str(f)) == {}

    def test_missing_file_raises_runtime(self, tmp_path):
        ghost = tmp_path / "ghost.yaml"
        with pytest.raises(RuntimeError):
            grps.load_rule_pack(str(ghost))

    def test_invalid_yaml_raises_runtime(self, tmp_path):
        f = tmp_path / "bad.yaml"
        f.write_text("groups: [unterminated", encoding="utf-8")
        with pytest.raises(RuntimeError):
            grps.load_rule_pack(str(f))

    def test_pyyaml_unavailable_raises(self, monkeypatch, tmp_path):
        monkeypatch.setattr(grps, "yaml", None)
        f = tmp_path / "x.yaml"
        f.write_text("x: 1", encoding="utf-8")
        with pytest.raises(RuntimeError):
            grps.load_rule_pack(str(f))


# ---------------------------------------------------------------------------
# dump_yaml
# ---------------------------------------------------------------------------
class TestDumpYaml:
    def test_basic_dump(self):
        out = grps.dump_yaml({"a": 1, "b": 2})
        assert "a:" in out
        assert "b:" in out

    def test_gitops_sorts_keys(self):
        # gitops=True → sort_keys=True (b after a regardless of input order)
        out = grps.dump_yaml({"b": 1, "a": 2}, gitops=True)
        assert out.index("a:") < out.index("b:")

    def test_unicode_preserved(self):
        out = grps.dump_yaml({"label": "中文"})
        assert "中文" in out

    def test_yaml_unavailable_raises(self, monkeypatch):
        monkeypatch.setattr(grps, "yaml", None)
        with pytest.raises(RuntimeError):
            grps.dump_yaml({"x": 1})


# ---------------------------------------------------------------------------
# process_rule_packs — orchestrator
# ---------------------------------------------------------------------------
class TestProcessRulePacks:
    def _make_pack(self, dir_path: Path, name: str, body: str) -> Path:
        f = dir_path / name
        f.write_text(body, encoding="utf-8")
        return f

    def test_no_packs_returns_error(self, tmp_path):
        rp = tmp_path / "rule-packs"
        rp.mkdir()
        out = tmp_path / "out"
        report = grps.process_rule_packs(str(rp), str(out))
        assert report["status"] == "error"
        assert any("No rule pack files" in e or "未找到" in e
                   for e in report["errors"])

    def test_dry_run_does_not_create_dirs_or_files(self, tmp_path):
        rp = tmp_path / "rule-packs"
        rp.mkdir()
        self._make_pack(rp, "rule-pack-x.yaml", (
            "groups:\n"
            "  - name: x-normalization\n"
            "    rules:\n"
            "      - record: metric_a\n"
            "        expr: sum(raw_metric)\n"
        ))
        out = tmp_path / "out"
        grps.process_rule_packs(str(rp), str(out), dry_run=True)
        assert not (out / "edge-rules").exists()
        assert not (out / "central-rules").exists()
        assert not (out / "validation-report.json").exists()

    def test_happy_path_writes_edge_central_and_report(self, tmp_path):
        rp = tmp_path / "rule-packs"
        rp.mkdir()
        self._make_pack(rp, "rule-pack-x.yaml", (
            "groups:\n"
            "  - name: x-normalization\n"
            "    rules:\n"
            "      - record: metric_a\n"
            "        expr: rate(raw_a[5m])\n"
            "  - name: x-threshold-normalization\n"
            "    rules:\n"
            "      - record: metric_a_threshold\n"
            "        expr: metric_a > 100\n"
            "  - name: x-alerts\n"
            "    rules:\n"
            "      - alert: HighMetricA\n"
            "        expr: metric_a_threshold > 0\n"
        ))
        out = tmp_path / "out"
        report = grps.process_rule_packs(str(rp), str(out))
        # Files written.
        assert (out / "edge-rules" / "rule-pack-x.yaml").exists()
        assert (out / "central-rules" / "rule-pack-x.yaml").exists()
        assert (out / "validation-report.json").exists()
        # Report shape.
        assert report["status"] == "success"
        assert report["validation"]["total_packs"] == 1
        assert report["validation"]["edge_rules"] == 1
        assert report["validation"]["central_rules"] == 2
        assert len(report["processed_files"]) == 1
        assert report["processed_files"][0]["edge_groups"] == 1
        assert report["processed_files"][0]["central_groups"] == 2

    def test_missing_metric_recorded_in_report(self, tmp_path):
        rp = tmp_path / "rule-packs"
        rp.mkdir()
        # Central references metric not produced by edge.
        self._make_pack(rp, "rule-pack-y.yaml", (
            "groups:\n"
            "  - name: y-normalization\n"
            "    rules:\n"
            "      - record: only_metric\n"
            "        expr: rate(raw[5m])\n"
            "  - name: y-alerts\n"
            "    rules:\n"
            "      - alert: HighX\n"
            "        expr: missing_metric > 0\n"
        ))
        out = tmp_path / "out"
        report = grps.process_rule_packs(str(rp), str(out))
        mismatches = report["validation"]["metric_mismatches"]
        assert len(mismatches) == 1
        assert mismatches[0]["file"] == "rule-pack-y.yaml"
        assert "missing_metric" in mismatches[0]["missing_in_edge"]
        # processed_files marks invalid.
        assert report["processed_files"][0]["valid"] is False

    def test_no_groups_warns(self, tmp_path):
        rp = tmp_path / "rule-packs"
        rp.mkdir()
        self._make_pack(rp, "rule-pack-empty.yaml", "groups: []\n")
        out = tmp_path / "out"
        report = grps.process_rule_packs(str(rp), str(out))
        assert any("no groups found" in w for w in report["warnings"])

    def test_yaml_load_error_recorded_per_file(self, tmp_path):
        rp = tmp_path / "rule-packs"
        rp.mkdir()
        self._make_pack(rp, "rule-pack-broken.yaml", "groups: [unterminated")
        self._make_pack(rp, "rule-pack-good.yaml", (
            "groups:\n"
            "  - name: g-normalization\n"
            "    rules: []\n"
        ))
        out = tmp_path / "out"
        report = grps.process_rule_packs(str(rp), str(out))
        # Good file processes; broken file logs error but doesn't abort.
        assert report["status"] == "error"
        assert any("rule-pack-broken.yaml" in e for e in report["errors"])

    def test_operator_mode_emits_crd_filenames(self, tmp_path):
        rp = tmp_path / "rule-packs"
        rp.mkdir()
        self._make_pack(rp, "rule-pack-op.yaml", (
            "groups:\n"
            "  - name: op-normalization\n"
            "    rules:\n"
            "      - record: m\n"
            "        expr: x\n"
            "  - name: op-alerts\n"
            "    rules:\n"
            "      - alert: A\n"
            "        expr: m > 0\n"
        ))
        out = tmp_path / "out"
        grps.process_rule_packs(str(rp), str(out), operator=True, namespace="ns")
        # Operator mode prefixes with edge-/central-.
        assert (out / "edge-rules" / "edge-rule-pack-op.yaml").exists()
        assert (out / "central-rules" / "central-rule-pack-op.yaml").exists()
        # Verify CRD shape in one of the files.
        import yaml
        crd = yaml.safe_load(
            (out / "edge-rules" / "edge-rule-pack-op.yaml").read_text("utf-8"),
        )
        assert crd["kind"] == "PrometheusRule"
        assert crd["metadata"]["namespace"] == "ns"


# ---------------------------------------------------------------------------
# main — CLI
# ---------------------------------------------------------------------------
class TestMain:
    @pytest.mark.parametrize("flags", [[], ["--json"]], ids=["text", "json"])
    def test_success_exits_zero(self, flags, tmp_path, monkeypatch, capsys, cli_argv):
        # Stub process_rule_packs to return clean report.
        monkeypatch.setattr(grps, "process_rule_packs", lambda **kw: {
            "status": "success",
            "errors": [],
            "warnings": [],
            "processed_files": [],
            "validation": {
                "total_packs": 1, "edge_rules": 0, "central_rules": 0,
                "metric_mismatches": [],
            },
        })
        cli_argv("generate_rule_pack_split.py", *flags)
        # #3216: under --json the status rides on the Report run() exits with
        assert _exit_code(grps.main) == 0

    @pytest.mark.parametrize("flags", [[], ["--json"]], ids=["text", "json"])
    def test_metric_mismatch_exits_one(self, flags, monkeypatch, cli_argv):
        monkeypatch.setattr(grps, "process_rule_packs", lambda **kw: {
            "status": "success",
            "errors": [],
            "warnings": [],
            "processed_files": [],
            "validation": {
                "total_packs": 1, "edge_rules": 0, "central_rules": 0,
                "metric_mismatches": [{"file": "x.yaml", "missing_in_edge": ["m"]}],
            },
        })
        cli_argv("generate_rule_pack_split.py", *flags)
        # #3216: under --json the status rides on the Report run() exits with
        assert _exit_code(grps.main) == 1

    @pytest.mark.parametrize("flags", [[], ["--json"]], ids=["text", "json"])
    def test_error_status_exits_two(self, flags, monkeypatch, cli_argv):
        monkeypatch.setattr(grps, "process_rule_packs", lambda **kw: {
            "status": "error",
            "errors": ["YAML parse failed"],
            "warnings": [],
            "processed_files": [],
            "validation": {
                "total_packs": 0, "edge_rules": 0, "central_rules": 0,
                "metric_mismatches": [],
            },
        })
        cli_argv("generate_rule_pack_split.py", *flags)
        # #3216: under --json the status rides on the Report run() exits with
        assert _exit_code(grps.main) == 2

    def test_json_flag_emits_json(self, monkeypatch, capsys, cli_argv):
        monkeypatch.setattr(grps, "process_rule_packs", lambda **kw: {
            "status": "success",
            "errors": [],
            "warnings": [],
            "processed_files": [],
            "validation": {
                "total_packs": 0, "edge_rules": 0, "central_rules": 0,
                "metric_mismatches": [],
            },
        })
        cli_argv("generate_rule_pack_split.py", "--json")
        _exit_code(grps.main)
        out = capsys.readouterr().out
        # Output is parseable JSON.
        payload = json.loads(out)
        assert payload["status"] == "success"

    def test_text_output_shows_warnings_and_mismatches(self, monkeypatch, capsys, cli_argv):
        monkeypatch.setattr(grps, "process_rule_packs", lambda **kw: {
            "status": "success",
            "errors": [],
            "warnings": ["wrong-name: no groups"],
            "processed_files": [],
            "validation": {
                "total_packs": 1, "edge_rules": 0, "central_rules": 0,
                "metric_mismatches": [
                    {"file": "y.yaml", "missing_in_edge": ["foo"]},
                ],
            },
        })
        cli_argv("generate_rule_pack_split.py")
        _exit_code(grps.main)
        out = capsys.readouterr().out
        assert "WARN: wrong-name: no groups" in out
        assert "y.yaml" in out
        assert "foo" in out

    def test_text_output_prints_the_edge_match_selector(self, monkeypatch, capsys, cli_argv, tmp_path):
        """What the operator pastes: every series an edge rule needs from central."""
        packs = tmp_path / "packs"
        packs.mkdir()
        (packs / "rule-pack-x.yaml").write_text(
            "groups:\n- name: x-normalization\n  rules:\n"
            "  - {record: 'tenant:x:sum', expr: 'x and on(tenant) (user_threshold or tenant_metadata_info)'}\n",
            encoding="utf-8")
        cli_argv("generate_rule_pack_split.py", "--rule-packs-dir", str(packs),
                 "--output-dir", str(tmp_path / "out"))
        with pytest.raises(SystemExit) as exc:
            grps.main()
        assert exc.value.code == 0
        assert """'{__name__=~"tenant_metadata_info|user_threshold"}'""" in capsys.readouterr().out

    def test_text_output_names_the_pack_that_stays_on_central(self, capsys, cli_argv, tmp_path):
        cli_argv("generate_rule_pack_split.py", "--output-dir", str(tmp_path / "out"))
        with pytest.raises(SystemExit) as exc:
            grps.main()
        assert exc.value.code == 0
        assert "rule-pack-platform.yaml" in capsys.readouterr().out

    def test_text_output_error_branch(self, monkeypatch, capsys, cli_argv):
        monkeypatch.setattr(grps, "process_rule_packs", lambda **kw: {
            "status": "error",
            "errors": ["parse failed"],
            "warnings": [],
            "processed_files": [],
            "validation": {
                "total_packs": 0, "edge_rules": 0, "central_rules": 0,
                "metric_mismatches": [],
            },
        })
        cli_argv("generate_rule_pack_split.py")
        _exit_code(grps.main)
        out = capsys.readouterr().out
        assert "ERROR: parse failed" in out


def test_a_directory_of_platform_packs_alone_is_refused_before_any_write(tmp_path):
    """#3755 review: a declared platform pack is not split (#1595 D1a), so a
    directory holding only one selects nothing — refused naming the flag, and
    no edge-rules/ central-rules/ made first."""
    import shutil
    import subprocess
    repo = Path(__file__).resolve().parents[2]
    rp = tmp_path / "rp"
    rp.mkdir()
    shutil.copy2(repo / "rule-packs" / "rule-pack-platform.yaml", rp)
    out = tmp_path / "out"
    proc = subprocess.run(
        [sys.executable, str(repo / "scripts" / "tools" / "ops" / "generate_rule_pack_split.py"),
         "--rule-packs-dir", str(rp), "--output-dir", str(out), "--json"],
        capture_output=True, text=True, encoding="utf-8", timeout=120,
        env={**os.environ, "DA_LANG": "en"})
    assert proc.returncode == 2, proc.stderr
    assert f"--rule-packs-dir {rp}: selects nothing" in proc.stderr, proc.stderr
    assert proc.stdout == ""
    assert not out.exists()
