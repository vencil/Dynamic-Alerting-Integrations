"""Tests for explain_route.py --trace mode (v2.1.0 route tracing)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys

import pytest
import yaml

_TOOLS_DIR = os.path.join(os.path.dirname(__file__), '..', '..', 'scripts', 'tools', 'ops')
sys.path.insert(0, _TOOLS_DIR)
sys.path.insert(0, os.path.join(_TOOLS_DIR, '..'))

import explain_route as er  # noqa: E402
import _lib_exitcodes  # noqa: E402


def _main(argv):
    """explain-route's main, its --json Report written the way run() writes
    it (#3216: the tool hands the document back, the lib prints it)."""
    return _lib_exitcodes.emit_result(er.main(argv))

# #2293: --trace asks Alertmanager (`amtool config routes test --tree`) where
# an alert goes. Tests about THAT verdict need a real amtool: they skip without
# one, and FAIL without one under VIBE_REQUIRE_AMTOOL=1 (the CI Python Tests
# jobs, which install it) — fixture `amtool_required` in tests/conftest.py.
needs_amtool = pytest.mark.usefixtures("amtool_required")


# Structured receivers (ADR-007 schema). #2293: the flat `receiver_type` key
# these fixtures used to carry is not read by the generator; the old trace read
# it directly (G1), so they passed without describing a routable tenant.
_WEBHOOK = {"type": "webhook", "url": "https://hook.example.com/a"}
_SLACK = {"type": "slack", "api_url": "https://hooks.slack.com/services/T/B/x"}
_EMAIL = {"type": "email", "to": ["oncall@example.com"],
          "smarthost": "smtp.example.com:587", "from": "am@example.com"}
_PAGERDUTY = {"type": "pagerduty", "service_key": "k"}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
def _make_parsed(
    *,
    routing_defaults=None,
    routing_profiles=None,
    tenant_profile_refs=None,
    explicit_routing=None,
    enforced_routing=None,
    all_tenants=None,
    dedup_configs=None,
    domain_policies=None,
    disabled_tenants=None,
):
    """Build a mock parsed config dict."""
    return {
        "routing_defaults": routing_defaults or {},
        "routing_profiles": routing_profiles or {},
        "tenant_profile_refs": tenant_profile_refs or {},
        "explicit_routing": explicit_routing or {},
        "enforced_routing": enforced_routing,
        "all_tenants": all_tenants or ["db-a"],
        "dedup_configs": dedup_configs or {},
        "domain_policies": domain_policies or {},
        "disabled_tenants": disabled_tenants or set(),
    }


# ---------------------------------------------------------------------------
# trace_alert_routing
# ---------------------------------------------------------------------------
class TestTraceAlertRouting:
    @needs_amtool
    def test_basic_trace(self):
        parsed = _make_parsed(
            routing_defaults={"receiver": _WEBHOOK},
            all_tenants=["db-a"],
        )
        trace = er.trace_alert_routing(parsed, "db-a", "HighCPU", "critical")
        assert trace["tenant"] == "db-a"
        assert trace["alertname"] == "HighCPU"
        assert trace["severity"] == "critical"
        assert len(trace["steps"]) == 5
        assert "webhook" in trace["final_receiver"]

    def test_profile_applied(self):
        parsed = _make_parsed(
            routing_defaults={"receiver": _WEBHOOK},
            routing_profiles={"team-a": {"group_wait": "15s"}},
            tenant_profile_refs={"db-a": "team-a"},
            all_tenants=["db-a"],
        )
        trace = er.trace_alert_routing(parsed, "db-a", "SlowQuery")
        # Profile ref should appear in step 1
        assert trace["steps"][0]["profile_ref"] == "team-a"

    @needs_amtool
    def test_enforced_routing_shows(self):
        parsed = _make_parsed(
            routing_defaults={"receiver": _WEBHOOK},
            enforced_routing={"enabled": True, "receiver": _PAGERDUTY},
            all_tenants=["db-a"],
        )
        trace = er.trace_alert_routing(parsed, "db-a", "Down", "critical")
        enforced_step = trace["steps"][2]  # step 3
        assert enforced_step["action"] == "enforced_routing"
        assert "pagerduty" in enforced_step.get("enforced_receiver", "")

    @needs_amtool
    def test_no_enforced_routing(self):
        parsed = _make_parsed(
            routing_defaults={"receiver": _SLACK},
            all_tenants=["db-a"],
        )
        trace = er.trace_alert_routing(parsed, "db-a", "Test")
        enforced_step = trace["steps"][2]
        assert "No enforced" in enforced_step["detail"]

    @needs_amtool
    def test_domain_policy_violation(self):
        parsed = _make_parsed(
            routing_defaults={"receiver": _EMAIL},
            domain_policies={
                "production": {
                    "tenants": ["db-a"],
                    "constraints": {"forbidden_receiver_types": ["email"]},
                }
            },
            all_tenants=["db-a"],
        )
        trace = er.trace_alert_routing(parsed, "db-a", "Test")
        policy_step = trace["steps"][4]
        assert policy_step["passed"] is False
        assert len(policy_step["violations"]) >= 1

    @needs_amtool
    def test_domain_policy_pass(self):
        parsed = _make_parsed(
            routing_defaults={"receiver": _WEBHOOK},
            domain_policies={
                "production": {
                    "tenants": ["db-a"],
                    "constraints": {"allowed_receiver_types": ["webhook", "pagerduty"]},
                }
            },
            all_tenants=["db-a"],
        )
        trace = er.trace_alert_routing(parsed, "db-a", "Test")
        policy_step = trace["steps"][4]
        assert policy_step["passed"] is True

    @needs_amtool
    def test_timing_defaults(self):
        parsed = _make_parsed(
            routing_defaults={"receiver": _WEBHOOK,
                              "group_wait": "10s", "repeat_interval": "1h"},
            all_tenants=["db-a"],
        )
        trace = er.trace_alert_routing(parsed, "db-a", "Test")
        assert trace["timing"]["group_wait"] == "10s"
        assert trace["timing"]["repeat_interval"] == "1h"

    def test_extra_labels(self):
        parsed = _make_parsed(all_tenants=["db-a"])
        trace = er.trace_alert_routing(
            parsed, "db-a", "CustomAlert", "warning",
            extra_labels={"namespace": "production", "db": "mysql"},
        )
        assert trace["labels"]["namespace"] == "production"
        assert trace["labels"]["db"] == "mysql"


# ---------------------------------------------------------------------------
# format_trace
# ---------------------------------------------------------------------------
class TestFormatTrace:
    def test_english_output(self):
        parsed = _make_parsed(
            routing_defaults={"receiver": _WEBHOOK},
            all_tenants=["db-a"],
        )
        trace = er.trace_alert_routing(parsed, "db-a", "Test")
        output = er.format_trace(trace, lang="en")
        assert "Route Trace" in output
        assert "db-a" in output
        assert "Final Result" in output

    def test_chinese_output(self):
        parsed = _make_parsed(
            routing_defaults={"receiver": _WEBHOOK},
            all_tenants=["db-a"],
        )
        trace = er.trace_alert_routing(parsed, "db-a", "Test")
        output = er.format_trace(trace, lang="zh")
        assert "路由追蹤" in output
        assert "最終結果" in output


# ---------------------------------------------------------------------------
# --label KEY=VALUE (#2264)：讓 trace 能帶 metric_group / routes 的 match key
# ---------------------------------------------------------------------------
_DEMO = "demo-label"

_LABEL_TREE = {"tenants": {_DEMO: {"_routing": {
    "receiver": {"type": "webhook", "url": "https://hooks.example.com/main"},
    "overrides": [{"metric_group": "mg-conn",
                   "receiver": {"type": "webhook",
                                "url": "https://hooks.example.com/mg"}}],
    "routes": [{"match": {"team": "x"},
                "receiver": {"type": "webhook",
                             "url": "https://hooks.example.com/teamx"}}],
}}}}


@pytest.fixture
def label_conf(tmp_path):
    d = tmp_path / "conf.d"
    d.mkdir()
    (d / f"{_DEMO}.yaml").write_text(yaml.safe_dump(_LABEL_TREE),
                                     encoding="utf-8")
    return d


def _run_trace(capsys, conf, *extra):
    rc = _main(["--config-dir", str(conf), "--tenant", _DEMO, "--trace",
                  "--json", *extra])
    out = capsys.readouterr().out
    assert rc == 0
    [trace] = json.loads(out)
    return trace


@pytest.fixture
def enforced_label_conf(label_conf):
    """The same tenant with `{{tenant}}` enforced routing: the merge puts the
    tenant route one level down, under the route that stands in for the root."""
    (label_conf / "_defaults.yaml").write_text(yaml.safe_dump({"_routing_enforced": {
        "enabled": True, "receiver": {"type": "webhook",
                                      "url": "https://noc.example.com/{{tenant}}"}}}),
        encoding="utf-8")
    return label_conf


class TestTraceLabelCliUnderEnforcedRouting:
    @needs_amtool
    @pytest.mark.parametrize("labels,sub", [
        (["--label", "metric_group=mg-conn"], "overrides[0]"),
        (["--label", "team=x"], "routes[0]"),
    ])
    def test_the_sub_route_is_named(self, capsys, enforced_label_conf, labels, sub):
        trace = _run_trace(capsys, enforced_label_conf, *labels)
        assert trace["steps"][1]["matched_sub_route"] == sub, trace["steps"][1]

    @needs_amtool
    def test_without_label_stays_on_main_receiver(self, capsys, enforced_label_conf):
        trace = _run_trace(capsys, enforced_label_conf)
        assert "matched_sub_route" not in trace["steps"][1]


class TestTraceLabelCli:
    @needs_amtool
    def test_metric_group_hits_override(self, capsys, label_conf):
        trace = _run_trace(capsys, label_conf, "--label", "metric_group=mg-conn")
        assert trace["steps"][1]["matched_sub_route"] == "overrides[0]"
        assert f"tenant-{_DEMO}-override-0" in trace["final_receiver"]

    @needs_amtool
    def test_routes_match_key_hits_route(self, capsys, label_conf):
        trace = _run_trace(capsys, label_conf, "--label", "team=x")
        assert trace["steps"][1]["matched_sub_route"] == "routes[0]"
        assert f"tenant-{_DEMO}-route-0" in trace["final_receiver"]

    @needs_amtool
    def test_override_wins_over_routes(self, capsys, label_conf):
        trace = _run_trace(capsys, label_conf, "--label", "team=x",
                           "--label", "metric_group=mg-conn")
        assert trace["steps"][1]["matched_sub_route"] == "overrides[0]"

    @needs_amtool
    def test_without_label_stays_on_main_receiver(self, capsys, label_conf):
        trace = _run_trace(capsys, label_conf)
        assert "matched_sub_route" not in trace["steps"][1]

    @needs_amtool
    def test_repeatable_value_with_equals_and_empty(self, capsys, label_conf):
        trace = _run_trace(capsys, label_conf, "--label", "q=a=b",
                           "--label", "empty=", "--label", "team=y")
        assert trace["labels"]["q"] == "a=b"
        assert trace["labels"]["empty"] == ""
        assert trace["labels"]["team"] == "y"
        assert "matched_sub_route" not in trace["steps"][1]

    def test_json_labels_include_extra_and_dedicated(self, capsys, label_conf):
        trace = _run_trace(capsys, label_conf, "--alertname", "A",
                           "--severity", "critical", "--label", "team=x")
        assert trace["labels"] == {"alertname": "A", "tenant": _DEMO,
                                   "severity": "critical", "team": "x"}

    @pytest.mark.parametrize("args, needle", [
        (["--label", "novalue"], "KEY=VALUE"),
        (["--label", "=v"], "invalid label name"),
        (["--label", "1bad=v"], "invalid label name"),
        (["--label", "bad-key=v"], "invalid label name"),
        (["--label", "team\n=x"], "invalid label name"),
        (["--label", "alertname=X"], "--alertname"),
        (["--label", "severity=critical"], "--severity"),
        (["--label", "tenant=other"], "--tenant"),
        (["--label", "team=x", "--label", "team=y"], "more than once"),
    ])
    def test_invalid_label_is_caller_error(self, capsys, label_conf, args, needle):
        with pytest.raises(SystemExit) as exc:
            _main(["--config-dir", str(label_conf), "--tenant", _DEMO,
                     "--trace", *args])
        assert exc.value.code == 2
        captured = capsys.readouterr()
        assert needle in captured.err
        assert captured.out == ""

    def test_label_without_trace_is_caller_error(self, capsys, label_conf):
        with pytest.raises(SystemExit) as exc:
            _main(["--config-dir", str(label_conf), "--label", "team=x"])
        assert exc.value.code == 2
        assert "only with --trace" in capsys.readouterr().err

    @pytest.mark.parametrize("flag, value", [
        ("--alertname", "A"), ("--severity", "critical"),
        # The default value, given explicitly, is still ignored without --trace.
        ("--severity", "warning"),
    ])
    def test_trace_input_without_trace_is_caller_error(
            self, capsys, label_conf, flag, value):
        """#2926: these have defaults, so they used to be dropped silently."""
        with pytest.raises(SystemExit) as exc:
            _main(["--config-dir", str(label_conf), flag, value])
        assert exc.value.code == 2
        captured = capsys.readouterr()
        assert f"{flag} is read only with --trace" in captured.err
        assert captured.out == ""

    @pytest.mark.parametrize("flag, value, key", [
        ("--alertname", "A", "alertname"), ("--severity", "critical", "severity"),
    ])
    def test_trace_input_with_trace_reaches_the_trace(
            self, capsys, label_conf, flag, value, key):
        """Control for the test above: same flag, now under --trace."""
        trace = _run_trace(capsys, label_conf, flag, value)
        assert trace["labels"][key] == value

    def test_trace_inputs_default_when_not_given(self, capsys, label_conf):
        trace = _run_trace(capsys, label_conf)
        assert trace["labels"]["alertname"] == "GenericAlert"
        assert trace["labels"]["severity"] == "warning"

    def test_control_chars_in_bad_label_are_escaped(self, capsys, label_conf):
        with pytest.raises(SystemExit):
            _main(["--config-dir", str(label_conf), "--tenant", _DEMO,
                     "--trace", "--label", "evil\n[PASS] ok"])
        assert "\n[PASS] ok" not in capsys.readouterr().err


class TestTraceExtraLabelsReserved:
    @pytest.mark.parametrize("key", ["alertname", "severity", "tenant"])
    def test_reserved_key_raises(self, key):
        parsed = _make_parsed(all_tenants=[_DEMO])
        with pytest.raises(ValueError, match=key):
            er.trace_alert_routing(parsed, _DEMO, "A", "warning",
                                   extra_labels={key: "v"})


# ---------------------------------------------------------------------------
# #2293: --trace walks the WHOLE rendered route tree with Alertmanager's rules
# ---------------------------------------------------------------------------
_TT = "demo-tree"
#: da-read's fixed sentence for a refusal by Alertmanager's loader (#3703).
_LOADER_REFUSED = "refused by Alertmanager's config loader (its reason is not printed"
_HOOK_MAIN = {"type": "webhook", "url": "https://hooks.example.com/main"}
_HOOK_NOC = {"type": "webhook", "url": "https://noc.example.com/hook"}
_HOOK_TEAM = {"type": "webhook", "url": "https://hooks.example.com/team"}


def _tree(tmp_path, routing=None, enforced=None, policy=None):
    """A conf.d with one tenant (_TT) and optional _routing_enforced / policy."""
    d = tmp_path / "conf.d"
    d.mkdir()
    tenant_routing = {"receiver": _HOOK_MAIN}
    tenant_routing.update(routing or {})
    (d / f"{_TT}.yaml").write_text(yaml.safe_dump(
        {"tenants": {_TT: {"_routing": tenant_routing}}}), encoding="utf-8")
    defaults: dict = {"defaults": {}}
    if enforced is not None:
        defaults["_routing_enforced"] = dict({"enabled": True}, **enforced)
    (d / "_defaults.yaml").write_text(yaml.safe_dump(defaults), encoding="utf-8")
    if policy is not None:
        (d / "_domain_policy.yaml").write_text(
            yaml.safe_dump({"domain_policies": policy}), encoding="utf-8")
    return d


def _trace(capsys, conf, *args, severity="warning", alertname="X"):
    rc = _main(["--config-dir", str(conf), "--tenant", _TT, "--trace",
                  "--alertname", alertname, "--severity", severity, "--json",
                  *args])
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    [trace] = json.loads(captured.out)
    return trace


def _trace_err(capsys, conf, *args):
    """``_trace`` that also returns what went to stderr."""
    rc = _main(["--config-dir", str(conf), "--tenant", _TT, "--trace",
                  "--json", *args])
    captured = capsys.readouterr()
    assert rc == 0, captured.err
    [trace] = json.loads(captured.out)
    return trace, captured.err


def _delivered(trace):
    return [h["receiver"] for h in trace["steps"][1]["matched_routes"]]


# Scenarios shared by the fixed-expectation tests and the amtool oracle:
# (id, tree kwargs, alertname, severity, --label args, receivers in AM order)
def _enf_re(matcher):
    return {"receiver": _HOOK_NOC, "match": [matcher]}


_ENF_MATCH = {"receiver": _HOOK_NOC,
              "match": ['severity=~"critical|warning", team!="x"']}
_ESC_ROUTES = {"routes": [{"match": {"team": 'a"b'}, "receiver": _HOOK_TEAM}]}
SCENARIOS = [
    ("watchdog", {}, "Watchdog", "none", [], ["watchdog-heartbeat"]),
    ("custom", {}, "X", "warning", ["component=custom"], [f"tenant-{_TT}"]),
    ("synthetic-probe", {}, "X", "warning", ["component=synthetic-probe"],
     ["synthetic-receiver"]),
    ("sentinel", {}, "X", "warning", ["component=sentinel"],
     ["sentinel-sinkhole"]),
    ("tenant-main", {}, "X", "warning", [], [f"tenant-{_TT}"]),
    ("enforced-match-all", {"enforced": {"receiver": _HOOK_NOC}}, "X",
     "warning", [], ["platform-enforced", f"tenant-{_TT}"]),
    ("enforced-skips-watchdog", {"enforced": {"receiver": _HOOK_NOC}},
     "Watchdog", "none", [], ["watchdog-heartbeat"]),
    ("enforced-multi-matcher-hit", {"enforced": _ENF_MATCH}, "X", "warning",
     [], ["platform-enforced", f"tenant-{_TT}"]),
    ("enforced-multi-matcher-severity-miss", {"enforced": _ENF_MATCH}, "X",
     "info", [], [f"tenant-{_TT}"]),
    ("enforced-multi-matcher-neq-miss", {"enforced": _ENF_MATCH}, "X",
     "critical", ["team=x"], [f"tenant-{_TT}"]),
    ("value-with-quote", {"routing": _ESC_ROUTES}, "X", "warning",
     ['team=a"b'], [f"tenant-{_TT}-route-0"]),
    ("value-without-quote", {"routing": _ESC_ROUTES}, "X", "warning",
     ["team=ab"], [f"tenant-{_TT}"]),
    # Regex semantics (should-fix of round 2): a leading inline flag, an
    # alternation anchored as a whole, and ASCII-only \d as in Go RE2.
    ("re-inline-flag", {"enforced": _enf_re('severity=~"(?i)CRITICAL"')},
     "X", "critical", [], ["platform-enforced", f"tenant-{_TT}"]),
    ("re-alternation-anchored", {"enforced": _enf_re('severity=~"crit|warning"')},
     "X", "critical", [], [f"tenant-{_TT}"]),
    ("re-alternation-hit", {"enforced": _enf_re('severity=~"crit|warning"')},
     "X", "warning", [], ["platform-enforced", f"tenant-{_TT}"]),
    ("re-digit-ascii-only", {"enforced": _enf_re('team=~"\\\\d"')},
     "X", "warning", ["team=\u0663"], [f"tenant-{_TT}"]),
    ("re-digit-ascii-hit", {"enforced": _enf_re('team=~"\\\\d"')},
     "X", "warning", ["team=7"], ["platform-enforced", f"tenant-{_TT}"]),
    ("re-casefold-non-ascii", {"enforced": _enf_re('team=~"(?i)CAF\u00c9"')},
     "X", "warning", ["team=caf\u00e9"], ["platform-enforced", f"tenant-{_TT}"]),
    ("label-value-special-chars", {"routing": {"routes": [
        {"match": {"team": 'q"u,o=t e\nx'}, "receiver": _HOOK_TEAM}]}},
     "X", "warning", ['team=q"u,o=t e\nx'], [f"tenant-{_TT}-route-0"]),
    # #1273: every tenant alert carries alert_source="tenant". The NOC route
    # the operator guide prescribes selects the VALUE "platform", so a tenant
    # critical reaches its own route only — no second delivery into the NOC
    # (the risk the old "alert_source is reserved for the platform" invariant
    # guarded). The platform alert still reaches the NOC.
    ("enforced-platform-skips-tenant-alert",
     {"enforced": _enf_re('alert_source="platform"')}, "X", "critical",
     ["alert_source=tenant"], [f"tenant-{_TT}"]),
    ("enforced-platform-takes-platform-alert",
     {"enforced": _enf_re('alert_source="platform"')}, "X", "critical",
     ["alert_source=platform"], ["platform-enforced", f"tenant-{_TT}"]),
    # …and the selector shape the guide warns against: on PRESENCE it takes
    # the tenant alert into the NOC as well — the dual delivery, measured.
    ("enforced-presence-takes-tenant-alert-too",
     {"enforced": _enf_re('alert_source!=""')}, "X", "critical",
     ["alert_source=tenant"], ["platform-enforced", f"tenant-{_TT}"]),
]


def _label_args(labels):
    out = []
    for kv in labels:
        out += ["--label", kv]
    return out


class TestBaseConfigFlag:
    def test_base_config_is_trace_only_and_checked(self, capsys, tmp_path):
        conf = _tree(tmp_path)
        with pytest.raises(SystemExit) as exc:
            _main(["--config-dir", str(conf), "--base-config", "x.yml"])
        assert exc.value.code == 2
        capsys.readouterr()
        # #3797: the declaration's refusal (`_lib_input.document`), rc 2 by `run()`.
        from _lib_exitcodes import CallerError
        with pytest.raises(CallerError, match=f"^--base-config {re.escape(str(tmp_path))}"
                                              r"/missing\.yml: "):
            _main(["--config-dir", str(conf), "--tenant", _TT, "--trace",
                   "--base-config", str(tmp_path / "missing.yml")])

    @pytest.mark.parametrize("receivers, reason", [
        ([{"slack_configs": [{"channel": "#x"}]}], "missing name in receiver"),
        ({"name": "ops"}, "cannot unmarshal"),
    ], ids=["receiver-without-name", "receivers-mapping"])
    def test_malformed_base_receivers_is_refused_by_alertmanagers_loader(
            self, capsys, tmp_path, receivers, reason):
        """#3206: --base-config is read by Alertmanager's loader (da-read),
        which refuses these before anything is assembled: rc 2 (they used to
        reach assemble_configmap's KeyError / TypeError and trace as
        "unknown", rc 0). #3703: da-read's fixed sentence, not the loader's
        reason, which can quote the file's values."""
        base = tmp_path / "base.yml"
        base.write_text(yaml.safe_dump({"route": {"receiver": "ops"},
                                        "receivers": receivers}),
                        encoding="utf-8")
        rc = _main(["--config-dir", str(_tree(tmp_path)), "--tenant", _TT,
                      "--trace", "--json", "--base-config", str(base)])
        err = capsys.readouterr().err
        assert rc == 2
        assert "Alertmanager's config loader refuses" in err and _LOADER_REFUSED in err
        assert reason not in err
        assert "Traceback" not in err

    def test_unassemblable_base_dict_is_unknown_not_a_crash(self, tmp_path):
        """A base dict with a receiver that has no `name` (only a direct
        caller can hand one now) is a refusal, not a crash. #1211 gap 2: the
        merge no longer indexes `r["name"]` on base receivers, so the verdict
        is Alertmanager's own loader's (#3703: da-read's fixed sentence)."""
        parsed = er._parse_config_files(str(_tree(tmp_path)))
        with pytest.raises(er.AssemblyRefusedByAlertmanager, match=re.escape(_LOADER_REFUSED)):
            er.build_trace_tree(parsed, {"global": {}, "route": {"receiver": "ops"},
                                         "receivers": [{"slack_configs": []}],
                                         "inhibit_rules": []})

    def test_trace_own_bug_is_not_swallowed(self, monkeypatch, tmp_path):
        """Only assemble_configmap's crash reads as a malformed base; a
        KeyError from the trace's own code must surface, not rc 0 + WARN."""
        def _boom(*_a, **_k):
            raise KeyError("injected")
        monkeypatch.setattr(er, "_conf_receiver_types", _boom)
        with pytest.raises(KeyError, match="injected"):
            _main(["--config-dir", str(_tree(tmp_path)), "--tenant", _TT,
                     "--trace", "--json"])


_SILENT_MODE_RULE = {
    "source_matchers": ['alertname="TenantSilentWarning"', 'tenant=~".+"'],
    "target_matchers": ['severity="warning"', 'tenant=~".+"',
                        'alert_source!="platform"'],
    "equal": ["tenant"]}


def _matcher_sets(rule):
    """A rule with its matcher lists as sets: Alertmanager's reading sorts
    the matchers of a list."""
    return {k: (sorted(v) if k.endswith("_matchers") else v) for k, v in rule.items()}


class TestInhibitRulesStep:
    """#2293: step 4 lists the inhibit rules and concludes nothing —
    suppression depends on which alerts fire at runtime. #3206: they are the
    rules as Alertmanager loads them (da-read), not the text's PyYAML reading."""

    def test_lists_the_rules_handed_to_amtool(self, capsys, tmp_path,
                                               monkeypatch):
        base = tmp_path / "base.yml"
        base.write_text(yaml.safe_dump({
            "route": {"receiver": "ops"}, "receivers": [{"name": "ops"}],
            "inhibit_rules": [_SILENT_MODE_RULE]}), encoding="utf-8")
        handed: list[str] = []

        def _stub(am_yml, *_a, **_k):
            handed.append(am_yml)
            return None, "stubbed"
        monkeypatch.setattr(er, "run_amtool_trace", _stub)
        conf = _tree(tmp_path)
        args = ["--base-config", str(base), "--label", "metric_group=mem"]
        trace = _trace(capsys, conf, *args)
        [am_yml] = handed
        rules = er.alertmanager_reading(am_yml)["inhibit_rules"]
        # the base's own rule is kept
        assert _matcher_sets(_SILENT_MODE_RULE) in [_matcher_sets(r) for r in rules]
        step4 = trace["steps"][3]
        assert yaml.safe_load(step4["inhibit_rules_yaml"]) == rules
        assert "not evaluate" in step4["detail"]
        assert not {"inhibited", "inhibit_reason"} & (set(trace) | set(step4))
        for lang, note in (("en", "does not evaluate"), ("zh", "不評估")):
            monkeypatch.setenv("DA_LANG", lang)
            assert _main(["--config-dir", str(conf), "--tenant", _TT,
                            "--trace", *args]) == 0
            out = capsys.readouterr().out
            assert note in out and "TenantSilentWarning" in out
            assert "Inhibited:" not in out and "抑制:" not in out

    @pytest.mark.parametrize("extra, value", [
        ("    since: 2020-01-01\n", ("since", "2020-01-01")),   # date value
        ("    !!binary aGk=: a\n", ("hi", "a")),                 # !!binary key
        ("    v: !!binary aGVsbG8=\n", ("v", "hello")),          # !!binary value
        ("    v: .nan\n", ("v", ".nan")),
        ("    v: .inf\n", ("v", ".inf")),
    ], ids=["v-date", "k-binary", "v-binary", "v-nan", "v-inf"])
    def test_values_are_alertmanagers_reading(self, capsys, tmp_path,
                                              monkeypatch, extra, value):
        """#3206: a base rule's label value is what Alertmanager's loader
        makes of it — a string (`.nan` is ".nan", a date its text), where
        PyYAML read a float or a date; --json stays strict JSON."""
        base = tmp_path / "base.yml"
        base.write_text(
            "route: {receiver: ops}\nreceivers: [{name: ops}]\n"
            "inhibit_rules:\n"
            "- target_match: {severity: info, tenant: x}\n"
            "  equal: [tenant]\n"
            "  source_match:\n    severity: critical\n    tenant: x\n"
            + extra, encoding="utf-8")
        monkeypatch.setattr(er, "run_amtool_trace", lambda *_a, **_k: (None, "stubbed"))
        conf = _tree(tmp_path)
        args = ["--config-dir", str(conf), "--tenant", _TT, "--trace",
                "--base-config", str(base)]
        assert _main([*args, "--json"]) == 0

        def _reject(const):
            raise ValueError(f"non-standard JSON constant {const}")
        [trace] = json.loads(capsys.readouterr().out, parse_constant=_reject)
        rules = yaml.safe_load(trace["steps"][3]["inhibit_rules_yaml"])
        key, want = value
        assert {key: want}.items() <= next(
            r["source_match"] for r in rules if "source_match" in r).items()
        assert _main(args) == 0
        assert "source_match:" in capsys.readouterr().out

    def test_a_label_name_alertmanager_refuses_is_a_refused_base(self, capsys, tmp_path):
        """#3206: a date KEY is the label name "2020-01-01" to Alertmanager,
        which refuses it: the base is refused (rc 2), not traced."""
        base = tmp_path / "base.yml"
        base.write_text(
            "route: {receiver: ops}\nreceivers: [{name: ops}]\n"
            "inhibit_rules:\n- equal: [tenant]\n"
            "  source_match:\n    severity: critical\n    2020-01-01: a\n",
            encoding="utf-8")
        rc = _main(["--config-dir", str(_tree(tmp_path)), "--tenant", _TT,
                      "--trace", "--base-config", str(base)])
        assert rc == 2
        err = capsys.readouterr().err
        # #3703: the loader's reason (`invalid label name "2020-01-01"`)
        # quotes the key; da-read prints its fixed sentence instead.
        assert _LOADER_REFUSED in err and "2020-01-01" not in err, err


@needs_amtool
def test_ambiguous_route_path_does_not_guess_timing():
    """Two rendered routes spell the same amtool path: the lookup must WARN
    and leave the timing unknown, not take the first."""
    am = {"route": {"receiver": "r", "routes": [
        {"matchers": ['team="x"'], "receiver": "x", "group_wait": "1s"},
        {"matchers": ['team="x"'], "receiver": "x", "group_wait": "2s"}]},
        "receivers": [{"name": "r"}, {"name": "x"}]}
    warnings: list[str] = []
    hits, unknown = er.run_amtool_trace(yaml.safe_dump(am), am["route"],
                                        {"team": "x"}, warn=warnings.append)
    assert unknown == ""
    assert [h["receiver"] for h in hits] == ["x"]
    assert hits[0]["nodes"] is None
    assert any("maps to 2 rendered routes" in w for w in warnings)


@needs_amtool
class TestTraceThroughAmtool:
    @pytest.mark.parametrize(
        "tree, alertname, severity, labels, expected",
        [s[1:] for s in SCENARIOS], ids=[s[0] for s in SCENARIOS])
    def test_delivered_receivers(self, capsys, tmp_path, tree, alertname,
                                 severity, labels, expected):
        trace = _trace(capsys, _tree(tmp_path, **tree), *_label_args(labels),
                       severity=severity, alertname=alertname)
        assert _delivered(trace) == expected

    def test_per_tenant_enforced_sibling_maps_without_warning(self, capsys,
                                                              tmp_path):
        """Real amtool renders both {tenant="<t>"} siblings identically; the
        lookup must still land on the tenant route, not guess."""
        conf = _tree(tmp_path, routing={"group_wait": "1m"}, enforced={
            "receiver": {"type": "webhook",
                         "url": "https://noc.example.com/{{tenant}}"},
            "group_wait": "5s"})
        trace, err = _trace_err(capsys, conf)
        assert "WARN" not in err
        assert _delivered(trace) == [f"platform-enforced-{_TT}", f"tenant-{_TT}"]
        assert trace["timing"]["group_wait"] == "1m"

    def test_watchdog_timing_is_its_own_route(self, capsys, tmp_path):
        trace = _trace(capsys, _tree(tmp_path), alertname="Watchdog",
                       severity="none")
        assert trace["timing"] == {"group_wait": "0s", "group_interval": "1m",
                                   "repeat_interval": "3m"}
        assert "watchdog-heartbeat" in trace["final_receiver"]

    def test_enforced_shown_only_when_it_matches(self, capsys, tmp_path):
        conf = _tree(tmp_path, enforced=_ENF_MATCH)
        hit = _trace(capsys, conf, severity="warning")
        assert hit["steps"][2]["enforced_receiver"] == "webhook → platform-enforced"
        miss = _trace(capsys, conf, severity="info")
        assert "enforced_receiver" not in miss["steps"][2]
        assert "not reached" in miss["steps"][2]["detail"]

    def test_enforced_does_not_replace_tenant_receiver(self, capsys, tmp_path):
        """G2: the NOC route is an additional delivery, not the tenant's."""
        trace = _trace(capsys, _tree(tmp_path, enforced={
            "receiver": {"type": "slack", "api_url": "https://hooks.slack.com/x"}}))
        assert trace["final_receiver"].startswith(f"webhook → tenant-{_TT} ")
        assert trace["steps"][2]["enforced_receiver"] == "slack → platform-enforced"

    def test_slack_receiver_type(self, capsys, tmp_path):
        """G1: the type comes from `receiver.type`, not a legacy key."""
        conf = _tree(tmp_path, routing={"receiver": {
            "type": "slack", "api_url": "https://hooks.slack.com/x",
            "channel": "#demo"}})
        trace = _trace(capsys, conf)
        assert trace["steps"][1]["receiver_type"] == "slack"
        assert trace["final_receiver"].startswith(f"slack → tenant-{_TT} ")
        _main(["--config-dir", str(conf), "--tenant", _TT, "--trace"])
        assert f"Receiver: slack → tenant-{_TT}" in capsys.readouterr().out

    def test_policy_checks_the_real_type(self, capsys, tmp_path):
        conf = _tree(
            tmp_path,
            routing={"receiver": {"type": "slack",
                                  "api_url": "https://hooks.slack.com/x"}},
            policy={"chat-free": {"tenants": [_TT], "constraints": {
                "forbidden_receiver_types": ["slack"]}}})
        step5 = _trace(capsys, conf)["steps"][4]
        assert step5["passed"] is False
        assert "forbids receiver type 'slack'" in step5["violations"][0]

    def test_timing_inherits_parent_by_parent(self, capsys, tmp_path):
        conf = _tree(tmp_path, routing={
            "group_wait": "1m",
            "routes": [{"match": {"team": "x"}, "receiver": _HOOK_TEAM,
                        "repeat_interval": "15m"}]})
        trace = _trace(capsys, conf, "--label", "team=x")
        # group_wait from the tenant route, group_interval from the root,
        # repeat_interval from the child itself.
        assert trace["timing"] == {"group_wait": "1m", "group_interval": "10s",
                                   "repeat_interval": "15m"}
        assert trace["steps"][1]["matched_sub_route"] == "routes[0]"

    def test_base_config_root_is_used_and_its_routes_kept(
            self, capsys, tmp_path):
        """#1211 gap 2: the assembly keeps the base's own routes (it used to
        replace them), between the platform routes and the tenant routes —
        so the base's `alertname="X"` route takes the trace's alert first."""
        conf = _tree(tmp_path)
        base = tmp_path / "base.yml"
        base.write_text(yaml.safe_dump({"route": {
            "receiver": "base-default", "group_wait": "45s",
            "routes": [{"matchers": ['alertname="X"'], "receiver": "stale"}]},
            "receivers": [{"name": "base-default"}, {"name": "stale"}]}),
            encoding="utf-8")
        trace = _trace(capsys, conf, "--base-config", str(base))
        assert _delivered(trace) == ["stale"]
        assert trace["timing"]["group_wait"] == "45s"

    def test_noc_receiver_type_is_not_policed_as_the_tenants(self, capsys,
                                                             tmp_path):
        """Step 5 judges the tenant's receiver, not the enforced copy."""
        conf = _tree(tmp_path, enforced={"receiver": _SLACK},
                     policy={"p": {"tenants": [_TT], "constraints": {
                         "forbidden_receiver_types": ["slack"]}}})
        trace = _trace(capsys, conf)
        assert _delivered(trace) == ["platform-enforced", f"tenant-{_TT}"]
        assert trace["steps"][4]["passed"] is True

    def test_base_config_global_reaches_alertmanager(self, capsys, tmp_path):
        """The trace hands amtool the generator's own assembly, `global:`
        included — a base receiver relying on global.slack_api_url loads."""
        base = tmp_path / "base.yml"
        base.write_text(yaml.safe_dump({
            "global": {"slack_api_url": "https://hooks.slack.com/services/T/B/x"},
            "route": {"receiver": "ops", "group_wait": "10s"},
            "receivers": [{"name": "ops", "slack_configs": [{"channel": "#ops"}]}],
        }), encoding="utf-8")
        trace, err = _trace_err(capsys, _tree(tmp_path), "--base-config", str(base))
        assert "WARN" not in err
        assert _delivered(trace) == [f"tenant-{_TT}"]

    @pytest.mark.parametrize("char", ["\r", "\x0c", "\u2028"])
    def test_line_break_like_chars_in_another_route(self, capsys, tmp_path, char):
        """amtool prints another tenant's matcher value with the character in
        it; only "\\n" ends a line, so the tree is still read."""
        d = tmp_path / "conf.d"
        d.mkdir()
        (d / "_defaults.yaml").write_text("defaults: {}\n", encoding="utf-8")
        (d / f"{_TT}.yaml").write_text(yaml.safe_dump({"tenants": {
            _TT: {"_routing": {"receiver": _HOOK_MAIN}},
            "other": {"_routing": {"receiver": _HOOK_MAIN, "routes": [
                {"match": {"team": f"a{char}b"}, "receiver": _HOOK_TEAM}]}}}}),
            encoding="utf-8")
        trace, err = _trace_err(capsys, d)
        assert "WARN" not in err
        assert _delivered(trace) == [f"tenant-{_TT}"]
        assert trace["timing"]["group_wait"] == "10s"

    def test_only_enforced_matched_has_no_root_fallback(self, capsys, tmp_path):
        """A tenant whose receiver the generator skips has no route; the
        match-all enforced route (continue: true) is then the only match and
        Alertmanager does NOT add the root receiver."""
        conf = _tree(tmp_path, routing={"receiver": {"type": "webhook"}},
                     enforced={"receiver": _HOOK_NOC})
        trace = _trace(capsys, conf)
        assert _delivered(trace) == ["platform-enforced"]
        assert trace["final_receiver"].startswith("webhook → platform-enforced ")
        assert "only the enforced route matched, no root fallback" \
            in trace["final_receiver"]
        assert trace["steps"][1]["receiver_type"] == "webhook"


# Alertmanager itself as the oracle (#2293), on the generator's full ConfigMap.
_GAR = os.path.join(_TOOLS_DIR, "generate_alertmanager_routes.py")


def _am_quote(value: str) -> str:
    return '"' + (value.replace("\\", "\\\\").replace('"', '\\"')
                  .replace("\n", "\\n")) + '"'


@needs_amtool
class TestTraceAgreesWithAmtool:
    @pytest.mark.parametrize(
        "tree, alertname, severity, labels, expected",
        [s[1:] for s in SCENARIOS], ids=[s[0] for s in SCENARIOS])
    def test_same_receivers_as_amtool(self, capsys, tmp_path, tree, alertname,
                                      severity, labels, expected):
        conf = _tree(tmp_path, **tree)
        cm = tmp_path / "cm.yaml"
        r = subprocess.run(
            [sys.executable, _GAR, "--config-dir", str(conf),
             "--output-configmap", "-o", str(cm)],
            capture_output=True, text=True, encoding="utf-8", timeout=300)
        assert r.returncode == 0, r.stdout + r.stderr
        am_yml = tmp_path / "alertmanager.yml"
        am_yml.write_text(yaml.safe_load(cm.read_text(encoding="utf-8"))
                          ["data"]["alertmanager.yml"], encoding="utf-8")
        trace = _trace(capsys, conf, *_label_args(labels), severity=severity,
                       alertname=alertname)
        am = subprocess.run(
            [shutil.which("amtool"), "config", "routes", "test",
             f"--config.file={am_yml}"]
            + [f"{k}={_am_quote(v)}" for k, v in trace["labels"].items()],
            capture_output=True, text=True, encoding="utf-8", timeout=300)
        assert am.returncode == 0, am.stdout + am.stderr
        assert am.stdout.strip().split(",") == _delivered(trace) == expected


@needs_amtool
class TestPolicyScope:
    """Step 5 applies only the policies whose ``tenants`` list the traced
    tenant — the same scope the generator's check_domain_policies uses."""

    def _conf(self, tmp_path, tenants):
        return _tree(
            tmp_path,
            routing={"receiver": {"type": "slack",
                                  "api_url": "https://hooks.slack.com/x"}},
            policy={"chat-free": {"tenants": tenants, "constraints": {
                "forbidden_receiver_types": ["slack"]}}})

    def test_policy_for_another_tenant_does_not_apply(self, capsys, tmp_path):
        step5 = _trace(capsys, self._conf(tmp_path, ["some-other-tenant"]))["steps"][4]
        assert step5["passed"] is True
        assert "violations" not in step5
        assert "(no domain policy lists it)" in step5["detail"]

    def test_policy_without_tenants_does_not_apply(self, capsys, tmp_path):
        conf = _tree(tmp_path, routing={"receiver": {
            "type": "slack", "api_url": "https://hooks.slack.com/x"}},
            policy={"p": {"constraints": {"forbidden_receiver_types": ["slack"]}}})
        assert _trace(capsys, conf)["steps"][4]["passed"] is True

    def test_policy_listing_the_tenant_applies(self, capsys, tmp_path):
        step5 = _trace(capsys, self._conf(tmp_path, [_TT]))["steps"][4]
        assert step5["passed"] is False

    def test_agrees_with_the_generator(self, tmp_path):
        """Both sides of the fork: the generator's own verdict on the tree."""
        from generate_alertmanager_routes import load_tenant_tree
        for tenants, flagged in ((["some-other-tenant"], False), ([_TT], True)):
            d = tmp_path / str(flagged)
            d.mkdir()
            conf = self._conf(d, tenants)
            schema_warnings = load_tenant_tree(str(conf)).schema_warnings
            assert any("slack" in w for w in schema_warnings) is flagged

    def test_listed_but_constraints_null_is_said_so(self, capsys, tmp_path):
        conf = _tree(tmp_path, routing={"receiver": _SLACK},
                     policy={"p": {"tenants": [_TT], "constraints": None}})
        step5 = _trace(capsys, conf)["steps"][4]
        assert step5["passed"] is True
        assert "(no usable domain policy lists it)" in step5["detail"]
        # #3116: null constraints is schema-legal "no constraint" (not an
        # unusable mapping); the note says so instead.
        assert "'constraints' is null, so nothing is enforced" in step5["notes"][0]

    def test_tenants_not_a_list_refuses_the_tree(self, capsys, tmp_path):
        # #3116: a `tenants` that is not a list is domain_policy_unusable,
        # which refuses the whole tree in every mode — --trace reads no
        # policy then (it used to note the policy and pass it).
        conf = _tree(tmp_path, routing={"receiver": _SLACK},
                     policy={"p": {"tenants": _TT, "constraints": {
                         "forbidden_receiver_types": ["slack"]}}})
        step5 = _trace(capsys, conf)["steps"][4]
        assert step5["passed"] is None
        assert step5["detail"] == ("Receiver-type constraints not evaluated: "
                                   "the generator refuses this config")

    def test_pass_claims_only_receiver_type_constraints(self, capsys, tmp_path):
        conf = _tree(tmp_path, routing={"receiver": _SLACK},
                     policy={"p": {"tenants": [_TT], "constraints": {
                         "allowed_receiver_types": ["slack"],
                         "max_repeat_interval": "1h"}}})
        step5 = _trace(capsys, conf)["steps"][4]
        assert step5["passed"] is True
        assert step5["detail"].startswith("Receiver-type constraints passed (p)")
        assert "not checked by --trace" in step5["detail"]
        assert "All domain policies passed" not in json.dumps(step5)


# The one path a real amtool cannot be made to take on demand: it answers
# non-zero. A minimal stand-in, first on PATH, that exits 1.
@pytest.fixture
def failing_amtool(tmp_path, monkeypatch):
    if sys.platform == "win32":
        pytest.skip("the stand-in is a POSIX script")
    bin_dir = tmp_path / "failing-amtool-bin"
    bin_dir.mkdir()
    stub = bin_dir / "amtool"
    stub.write_text("#!/bin/sh\necho 'amtool: error: parse error' >&2\nexit 1\n",
                    encoding="utf-8")
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))


def test_amtool_failure_is_unknown_not_a_crash(capsys, tmp_path, failing_amtool):
    rc = _main(["--config-dir", str(_tree(tmp_path)), "--tenant", _TT,
                  "--trace", "--json"])
    captured = capsys.readouterr()
    assert rc == 0
    assert "failed (rc=1)" in captured.err and "parse error" in captured.err
    [trace] = json.loads(captured.out)
    assert trace["final_receiver"] == "(unknown: amtool gave no verdict)"


class TestWithoutAmtool:
    @pytest.fixture(autouse=True)
    def _no_amtool(self, tmp_path, monkeypatch):
        empty = tmp_path / "empty-bin"
        empty.mkdir()
        monkeypatch.setenv("PATH", str(empty))

    def test_json_says_unknown_and_keeps_the_key_set(self, capsys, tmp_path):
        conf = _tree(tmp_path)
        rc = _main(["--config-dir", str(conf), "--tenant", _TT, "--trace",
                      "--json"])
        captured = capsys.readouterr()
        assert rc == 0
        assert "WARN: Not validated by Alertmanager: amtool not found on PATH" \
            in captured.err
        [trace] = json.loads(captured.out)
        assert set(trace) == {"tenant", "alertname", "severity", "labels",
                              "steps", "final_receiver", "timing",
                              "policy_refused", "policy_applied"}  # #3142
        assert trace["final_receiver"] == "(unknown: amtool not found)"
        step2 = trace["steps"][1]
        assert step2["matched_routes"] == []
        assert any(f"tenant-{_TT}" in row for row in step2["rendered_tree"])
        assert trace["steps"][4]["passed"] is True  # no policy at all

    def test_text_prints_the_rendered_tree(self, capsys, tmp_path):
        conf = _tree(tmp_path)
        assert _main(["--config-dir", str(conf), "--tenant", _TT,
                        "--trace"]) == 0
        out = capsys.readouterr().out
        assert "Rendered route tree (not evaluated by Alertmanager):" in out
        assert "Receiver: (unknown: amtool not found)" in out
        assert "Timing: group_wait=(unknown)" in out

    def test_policy_with_type_constraint_is_not_evaluated(self, capsys, tmp_path):
        conf = _tree(tmp_path, routing={"receiver": _SLACK},
                     policy={"p": {"tenants": [_TT], "constraints": {
                         "forbidden_receiver_types": ["slack"]}}})
        step5 = _trace(capsys, conf)["steps"][4]
        assert step5["passed"] is None
        assert "not evaluated" in step5["detail"]


# ---------------------------------------------------------------------------
# #2293: trees the generator refuses before building anything
# ---------------------------------------------------------------------------
_GEN = os.path.join(_TOOLS_DIR, "generate_alertmanager_routes.py")
_REFUSED = "(unknown: the generator refuses this config)"


def _refused_tree(tmp_path, kind):
    conf = _tree(tmp_path)
    if kind == "duplicate-tenant":
        (conf / "other.yaml").write_text(yaml.safe_dump(
            {"tenants": {_TT: {"_routing": {"receiver": _HOOK_TEAM}}}}),
            encoding="utf-8")
    else:  # a second tenant file that does not parse
        (conf / "broken.yaml").write_text(
            "tenants:\n  tb: {_routing: {receiver: {type: webhook, url: 'x}}}\n",
            encoding="utf-8")
    return conf


def _assert_trace_refused(conf, *extra):
    """A file da-guard validation names: the trace refuses the run with the
    shared refusal, the file named (#3206) — it no longer reports a tree it
    could not read whole as unknown, rc 0."""
    from _go_refusal import go_refused, refuses
    with refuses(*go_refused(conf)):
        _main(["--config-dir", str(conf), "--tenant", _TT, "--trace", *extra])


@pytest.mark.parametrize("kind", ["duplicate-tenant", "unreadable-file"])
class TestGeneratorRefusedTree:
    """`--output-configmap` exits 1 on these trees (#1460 / #2315), so the
    trace has no tree to show: unknown + the generator's own words, rc 0 —
    for a tree the generator refuses for its content (a tenant declared
    twice). A file it cannot read is a path da-guard validation names: the
    trace itself refuses then (#3206)."""

    def _generator(self, conf):
        return subprocess.run(
            [sys.executable, _GEN, "--config-dir", str(conf),
             "--output-configmap", "--dry-run"],
            capture_output=True, text=True, encoding="utf-8", timeout=60,
            env=dict(os.environ, DA_LANG="en", PYTHONUTF8="1"))

    def test_generator_still_refuses_with_same_message(self, tmp_path, kind):
        gen = self._generator(_refused_tree(tmp_path, kind))
        assert gen.returncode == 1, gen.stderr
        head = {"duplicate-tenant": "FAIL: 1 tenant(s) declared in more than "
                "one file — nothing was written or applied:",
                "unreadable-file": "FAIL: 1 config file(s) could not be read "
                "— refusing to treat the remaining 2 as the whole tree:"}[kind]
        assert head in gen.stderr.splitlines()
        assert "Written to" not in gen.stdout

    def test_json_is_unknown_with_the_generator_message(
            self, capsys, tmp_path, kind):
        conf = _refused_tree(tmp_path, kind)
        if kind == "unreadable-file":
            _assert_trace_refused(conf, "--json")
            return
        trace, err = _trace_err(capsys, conf)
        assert trace["final_receiver"] == _REFUSED
        assert trace["steps"][1]["matched_routes"] == []
        assert trace["steps"][3]["inhibit_rules_yaml"] is None
        assert "WARN: the generator refuses this config" in err
        # Every FAIL line the generator prints, verbatim, as a WARN.
        gen_fail = [ln for ln in self._generator(conf).stderr.splitlines()
                    if ln.startswith("FAIL:")]
        assert gen_fail and all(f"WARN: {ln}" in err for ln in gen_fail)

    def test_text_is_unknown(self, capsys, tmp_path, kind):
        conf = _refused_tree(tmp_path, kind)
        if kind == "unreadable-file":
            _assert_trace_refused(conf)
            return
        assert _main(["--config-dir", str(conf), "--tenant", _TT,
                        "--trace"]) == 0
        captured = capsys.readouterr()
        assert f"Receiver: {_REFUSED}" in captured.out
        assert "WARN: the generator refuses this config" in captured.err


# ---------------------------------------------------------------------------
# #2326 × #2293: the hierarchical conf.d through the trace
# ---------------------------------------------------------------------------
_EMAIL_RD = {"receiver": _EMAIL, "group_wait": "30s"}
_SLACK_RD = {"receiver": _SLACK}


def _nested_tree(tmp_path, team_defaults):
    """Root tenant `roota` + `team/nestedb` with *team_defaults* as the
    `team/_defaults.yaml` body (the root routes by email)."""
    d = tmp_path / "conf.d"
    (d / "team").mkdir(parents=True)
    (d / "_defaults.yaml").write_text(yaml.safe_dump(
        {"defaults": {"mysql_connections": 80},
         "_routing_defaults": _EMAIL_RD}), encoding="utf-8")
    (d / "roota.yaml").write_text(yaml.safe_dump(
        {"tenants": {"roota": {"mysql_connections": "70"}}}), encoding="utf-8")
    (d / "team" / "_defaults.yaml").write_text(yaml.safe_dump(team_defaults),
                                               encoding="utf-8")
    (d / "team" / "nestedb.yaml").write_text(yaml.safe_dump(
        {"tenants": {"nestedb": {"mysql_connections": "70"}}}), encoding="utf-8")
    return d


@needs_amtool
class TestSubdirectoryTenantTrace:
    """A tenant below the conf.d root gets a route since #2326; the trace
    finds it in the generator's full ConfigMap, and Alertmanager's verdict on
    that ConfigMap is the trace's."""

    @pytest.mark.parametrize("tenant, rtype", [("nestedb", "slack"),
                                               ("roota", "email")])
    def test_same_receivers_as_amtool(self, capsys, tmp_path, tenant, rtype):
        conf = _nested_tree(tmp_path, {"_routing_defaults": _SLACK_RD})
        cm = tmp_path / "cm.yaml"
        r = subprocess.run(
            [sys.executable, _GAR, "--config-dir", str(conf),
             "--output-configmap", "-o", str(cm)],
            capture_output=True, text=True, encoding="utf-8", timeout=300)
        assert r.returncode == 0, r.stdout + r.stderr
        am_yml = tmp_path / "alertmanager.yml"
        am_yml.write_text(yaml.safe_load(cm.read_text(encoding="utf-8"))
                          ["data"]["alertmanager.yml"], encoding="utf-8")
        rc = _main(["--config-dir", str(conf), "--tenant", tenant,
                      "--trace", "--json"])
        captured = capsys.readouterr()
        assert rc == 0, captured.err
        [trace] = json.loads(captured.out)
        am = subprocess.run(
            [shutil.which("amtool"), "config", "routes", "test",
             f"--config.file={am_yml}"]
            + [f"{k}={_am_quote(v)}" for k, v in trace["labels"].items()],
            capture_output=True, text=True, encoding="utf-8", timeout=300)
        assert am.returncode == 0, am.stdout + am.stderr
        assert am.stdout.strip().split(",") == _delivered(trace) \
            == [f"tenant-{tenant}"]
        # `team/_defaults.yaml` replaces the root's receiver for its subtree
        # only (ADR-017 Decision 9: deeper wins, per top-level key).
        assert trace["steps"][1]["receiver_type"] == rtype
        assert trace["timing"]["group_wait"] == "30s"


class TestRoutingTreeRefusedTrace:
    """`_routing_enforced` below the root: the generator refuses the tree
    (#2326, rc 2) before building anything, so the trace shows its words,
    unknown, rc 0 — and says it once (no second spelling from main())."""

    _ENFORCED_BELOW = {"_routing_enforced": {"enabled": True,
                                             "receiver": _HOOK_NOC}}

    def test_trace_shows_generator_refusal(self, capsys, tmp_path):
        conf = _nested_tree(tmp_path, self._ENFORCED_BELOW)
        gen = subprocess.run(
            [sys.executable, _GEN, "--config-dir", str(conf),
             "--output-configmap", "--dry-run"],
            capture_output=True, text=True, encoding="utf-8", timeout=60,
            env=dict(os.environ, DA_LANG="en", PYTHONUTF8="1"))
        assert gen.returncode == 2, gen.stderr
        assert "Written to" not in gen.stdout
        refusal = [ln for ln in gen.stderr.splitlines()
                   if ln.startswith("ERROR:") or ln.startswith("  ")]
        assert refusal and "routing-tree error(s)" in refusal[0]
        rc = _main(["--config-dir", str(conf), "--tenant", "nestedb",
                      "--trace", "--json"])
        captured = capsys.readouterr()
        assert rc == 0, captured.err
        [trace] = json.loads(captured.out)
        assert trace["final_receiver"] == _REFUSED
        assert trace["steps"][1]["matched_routes"] == []
        assert trace["steps"][3]["inhibit_rules_yaml"] is None
        assert ("WARN: the generator refuses this config "
                "(generate_alertmanager_routes.py exits 2):") in captured.err
        assert all(f"WARN: {ln}" in captured.err for ln in refusal)
        assert "generate-routes refuses this tree" not in captured.err

    def test_non_trace_still_warns(self, capsys, tmp_path):
        conf = _nested_tree(tmp_path, self._ENFORCED_BELOW)
        assert _main(["--config-dir", str(conf), "--tenant", "nestedb",
                        "--json"]) == 0
        err = capsys.readouterr().err
        assert "generate-routes refuses this tree" in err


# ---------------------------------------------------------------------------
# #2435: subtree domain policies (#2326 (d)) through the trace, and the
# policy step's icon following its verdict
# ---------------------------------------------------------------------------
_T_ROOT_POLICED = "t-other"   # named by the root policy
_T_ROOT_FREE = "t-a"          # named by no policy that reaches it
_T_TEAM = "t-team"            # lives in team/, named by team/'s policy
_EMAIL_FORBIDDEN = {"forbidden_receiver_types": ["email"]}


def _policy_tree(tmp_path, team_tenants=(_T_TEAM,)):
    """Root routes by email; the root policy `fin` names the root tenant
    _T_ROOT_POLICED, `team/_domain_policy.yaml`'s `teamp` names
    *team_tenants*. Tenants: _T_ROOT_POLICED, _T_ROOT_FREE (root), _T_TEAM
    (team/)."""
    d = tmp_path / "conf.d"
    (d / "team").mkdir(parents=True)

    def _w(rel, body):
        (d / rel).write_text(yaml.safe_dump(body), encoding="utf-8")

    _w("_defaults.yaml", {
        "defaults": {"cpu_usage_percent": 80},
        "_routing_defaults": {"receiver": {
            "type": "email", "to": ["oncall@example.com"],
            "from": "alerting@example.com",
            "smarthost": "smtp.example.com:587"}}})
    _w("_domain_policy.yaml", {"domain_policies": {"fin": {
        "tenants": [_T_ROOT_POLICED], "constraints": _EMAIL_FORBIDDEN}}})
    _w("team/_domain_policy.yaml", {"domain_policies": {"teamp": {
        "tenants": list(team_tenants), "constraints": _EMAIL_FORBIDDEN}}})
    for rel, tenant in ((f"{_T_ROOT_POLICED}.yaml", _T_ROOT_POLICED),
                        (f"{_T_ROOT_FREE}.yaml", _T_ROOT_FREE),
                        (f"team/{_T_TEAM}.yaml", _T_TEAM)):
        _w(rel, {"tenants": {tenant: {"cpu_usage_percent": "85"}}})
    return d


def _parsed(conf):
    from generate_alertmanager_routes import _parse_config_files
    return _parse_config_files(str(conf))


class TestSubtreePolicyScopeNoAmtool:
    """The policy set step 5 applies, judged without Alertmanager."""

    def test_subtree_policy_applies_to_its_tenant(self, tmp_path):
        applicable, inert = er._policies_for_tenant(
            _parsed(_policy_tree(tmp_path)), _T_TEAM)
        assert applicable == [("teamp", {"email"}, set())]
        assert inert == []

    def test_root_policy_still_applies(self, tmp_path):
        applicable, _ = er._policies_for_tenant(
            _parsed(_policy_tree(tmp_path)), _T_ROOT_POLICED)
        assert [name for name, _f, _a in applicable] == ["fin"]

    def test_unlisted_root_tenant_meets_no_policy(self, tmp_path):
        assert er._policies_for_tenant(
            _parsed(_policy_tree(tmp_path)), _T_ROOT_FREE) == ([], [])

    def test_subtree_tenant_violation_is_reported(self, tmp_path):
        step = er._policy_step(_parsed(_policy_tree(tmp_path)), _T_TEAM,
                               ["email"])
        assert step["passed"] is False
        assert step["violations"] == [
            "Domain 'teamp' forbids receiver type 'email'"]

    def test_out_of_scope_entry_is_not_enforced_and_said_so(self, tmp_path):
        """check_policy_scope: `team/`'s policy naming a ROOT tenant does not
        reach it — the generator does not enforce the entry, nor does the
        trace; the generator's finding travels as a note."""
        conf = _policy_tree(tmp_path, team_tenants=(_T_TEAM, _T_ROOT_FREE))
        step = er._policy_step(_parsed(conf), _T_ROOT_FREE, ["email"])
        assert step["passed"] is True
        assert "violations" not in step
        [note] = step["notes"]
        assert (f"domain_policy 'teamp' in team/_domain_policy.yaml names "
                f"tenant '{_T_ROOT_FREE}', which lives outside this "
                f"policy's subtree team/") in note
        assert "NOT enforced" in note


class TestCollectionReceiverTypeEntryNoAmtool:
    """#2758 read a collection receiver-type entry leniently here (no type,
    the string entries enforced). #3116: an entry that is not a receiver
    type refuses the tree (`tree_refusal`), and step 5 then reads no policy
    — so a collection entry, `~` or an unknown name never reaches the
    policy reader, and the step says why it judged nothing."""

    @staticmethod
    def _step(constraints, types, refused=False):
        parsed = {"domain_policies": {"fin": {"tenants": ["t1"],
                                              "constraints": constraints}}}
        return er._policy_step(parsed, "t1", types, refused)

    @pytest.mark.parametrize("entry", [{"a": 1}, ["a"], None, "webhok"],
                             ids=["dict", "list", "null", "unknown-name"])
    def test_a_refused_tree_reads_no_policy(self, entry):
        step = self._step({"forbidden_receiver_types": ["email", entry],
                           "allowed_receiver_types": [entry]}, ["email"],
                          refused=True)
        assert step["passed"] is None
        assert step["detail"] == ("Receiver-type constraints not evaluated: "
                                  "the generator refuses this config")
        assert "violations" not in step

    def test_receiver_types_are_still_enforced(self):
        step = self._step({"forbidden_receiver_types": ["email"],
                           "allowed_receiver_types": ["slack", "email"]},
                          ["email"])
        assert step["violations"] == [
            "Domain 'fin' forbids receiver type 'email'"]
        step = self._step({"allowed_receiver_types": ["slack", "email"]},
                          ["webhook"])
        assert step["violations"] == [
            "Domain 'fin' only allows ['email', 'slack'], got 'webhook'"]


class TestPolicyStepIcon:
    """The step-5 heading's icon is the verdict (``passed``); the other
    steps keep their kind icon."""

    @staticmethod
    def _headings(passed):
        trace = {"tenant": "t", "alertname": "A", "severity": "warning",
                 "labels": {}, "final_receiver": "x",
                 "timing": {k: None for k in er._TIMING_KEYS},
                 "steps": [
                     {"step": 3, "action": "enforced_routing", "detail": "d"},
                     {"step": 5, "action": "policy_check", "detail": "d",
                      "passed": passed}]}
        lines = er.format_trace(trace).splitlines()
        return ([ln for ln in lines if "Step 5:" in ln][0].split()[0],
                [ln for ln in lines if "Step 3:" in ln][0].split()[0])

    @pytest.mark.parametrize("passed, icon", [(True, "✅"), (False, "⚠"),
                                              (None, "❔")])
    def test_icon_follows_verdict(self, passed, icon):
        step5, step3 = self._headings(passed)
        assert step5 == icon
        assert step3 == "🛡️"


def _generator_policy_findings(conf):
    """`generate-routes --validate --strict` on *conf*: its rc, its
    (policy, tenant) receiver-type violations, its out-of-scope entries."""
    r = subprocess.run(
        [sys.executable, _GEN, "--config-dir", str(conf), "--validate",
         "--strict"],
        capture_output=True, text=True, encoding="utf-8", timeout=120,
        env=dict(os.environ, DA_LANG="en", PYTHONUTF8="1"))
    text = r.stdout + r.stderr
    violations = set(re.findall(
        r"ERROR: domain_policy '([\w-]+)', tenant '([\w-]+)': receiver type",
        text))
    out_of_scope = set(re.findall(
        r"ERROR: domain_policy '([\w-]+)' in \S+ names tenant '([\w-]+)', "
        r"which lives outside", text))
    return r.returncode, violations, out_of_scope


@needs_amtool
class TestSubtreePolicyTrace:
    """Whole `--trace` runs on the #2435 tree; the verdicts match
    `generate-routes --validate --strict`."""

    @staticmethod
    def _step5(capsys, conf, tenant):
        rc = _main(["--config-dir", str(conf), "--tenant", tenant,
                      "--trace"])
        out = capsys.readouterr().out
        assert rc == 0
        lines = out.splitlines()
        i = next(i for i, ln in enumerate(lines) if "Step 5:" in ln)
        return lines[i], "\n".join(lines[i:])

    def test_text_trace_per_tenant(self, capsys, tmp_path):
        conf = _policy_tree(tmp_path)
        head, body = self._step5(capsys, conf, _T_TEAM)
        assert head.split()[0] == "⚠"
        assert "⚠ Domain 'teamp' forbids receiver type 'email'" in body
        head, body = self._step5(capsys, conf, _T_ROOT_POLICED)
        assert head.split()[0] == "⚠"
        assert "⚠ Domain 'fin' forbids receiver type 'email'" in body
        head, body = self._step5(capsys, conf, _T_ROOT_FREE)
        assert head.split()[0] == "✅"
        assert "forbids" not in body

    @pytest.mark.parametrize("team_tenants", [(_T_TEAM,),
                                              (_T_TEAM, _T_ROOT_FREE)],
                             ids=["in-scope", "out-of-scope-entry"])
    def test_agrees_with_generate_routes_strict(self, capsys, tmp_path,
                                                team_tenants):
        conf = _policy_tree(tmp_path, team_tenants=team_tenants)
        rc, gen_violations, gen_oos = _generator_policy_findings(conf)
        assert rc == 1
        trace_violations = set()
        for tenant in (_T_TEAM, _T_ROOT_POLICED, _T_ROOT_FREE):
            assert _main(["--config-dir", str(conf), "--tenant", tenant,
                            "--trace", "--json"]) == 0
            [trace] = json.loads(capsys.readouterr().out)
            step5 = trace["steps"][4]
            for v in step5.get("violations", []):
                trace_violations.add((v.split("'")[1], tenant))
            oos = {(n.split("'")[1], tenant) for n in step5.get("notes", [])
                   if "outside this policy's subtree" in n}
            assert oos == {row for row in gen_oos if row[1] == tenant}
        assert trace_violations == gen_violations == {
            ("fin", _T_ROOT_POLICED), ("teamp", _T_TEAM)}
        assert gen_oos == ({("teamp", _T_ROOT_FREE)}
                           if _T_ROOT_FREE in team_tenants else set())
