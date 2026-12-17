"""#1533 §1: a degraded platform-alert probe set takes part in the verdict.

When ``configmap-rules-platform.yaml`` cannot be found / read / yields no
platform alert, the identity probe set falls back to a 6-entry constant, and
``assert_platform_alerts_not_tenant_silenceable`` can no longer see a
tenant-triggered inhibit rule that silences a platform alert outside it
(fail-OPEN). Owner decision D4 (d):

* render paths (``--output-configmap``, ``--apply``) refuse with rc 2 when the
  OPERATOR-supplied inhibit rules (base config / cluster config) hold a
  tenant-triggered rule — "could not verify", nothing written or applied;
* without such a rule the run keeps today's behaviour (WARN only);
* ``--validate`` keeps its exit code and prints one summary line.

Degradation is simulated by making ``_find_platform_rules_configmap`` return
None and clearing the cache; ``monkeypatch.setattr`` on the module globals
restores the real cache for the next test in the worker.
"""
from __future__ import annotations

import importlib
import json
import subprocess
import sys

import pytest
import yaml

from _lib_exitcodes import EXIT_CALLER_ERROR, EXIT_OK, EXIT_VIOLATION
from _kubectl_fake import run_from_argv as kubectl_from_argv  # noqa: E402  (#3539)

_VALIDATE = importlib.import_module("_grar_validate")

# Tenant-triggered, targets a platform alert that is in the FULL pack but NOT
# in the 6-entry fallback — the measured fail-open shape from the issue.
_TENANT_RULE = {"source_matchers": ['tenant=~".+"', 'severity="critical"'],
                "target_matchers": ['alertname="CronJobLastRunFailed"']}
# Not tenant-triggered: out of scope for the invariant either way.
_BENIGN_RULE = {"source_matchers": ['severity="critical"'],
                "target_matchers": ['severity="info"']}


def _fresh_cache(monkeypatch):
    for name, value in (("_PLATFORM_IDENTITY_CACHE", None),
                        ("_PLATFORM_DEGRADED_REASON", None),
                        ("_PLATFORM_DEGRADED_WARNED", False)):
        monkeypatch.setattr(_VALIDATE, name, value)


@pytest.fixture
def degraded(monkeypatch):
    _fresh_cache(monkeypatch)
    monkeypatch.setattr(_VALIDATE, "_find_platform_rules_configmap",
                        lambda: None)
    assert _VALIDATE.probe_set_is_degraded()
    # the check above filled the cache and spent the warn-once flag; the run
    # under test must do its own lookup, as a fresh process would
    _fresh_cache(monkeypatch)


@pytest.fixture
def full(monkeypatch):
    _fresh_cache(monkeypatch)
    assert not _VALIDATE.probe_set_is_degraded(), (
        "the repo pack must be reachable for the control cases")


@pytest.fixture
def tenant_dir(tmp_path):
    d = tmp_path / "conf.d"
    d.mkdir()
    (d / "t1.yaml").write_text(
        "tenants:\n  t1:\n    _routing:\n"
        "      receiver:\n        type: webhook\n"
        "        url: https://hooks.example.com/alert\n",
        encoding="utf-8")
    return d


def _main(monkeypatch, tmp_path, *argv) -> int:
    gar = importlib.import_module("generate_alertmanager_routes")
    monkeypatch.setenv("PATH", str(tmp_path))          # an empty PATH
    monkeypatch.setattr(sys, "argv", ["generate_alertmanager_routes.py", *argv])
    # Only SystemExit (or a normal return) may leave main(): any other
    # exception IS the traceback this change must not produce.
    try:
        gar.main()
    except SystemExit as exc:
        return exc.code if exc.code is not None else EXIT_OK
    return EXIT_OK


def _render(monkeypatch, tmp_path, config_dir, rule):
    base = tmp_path / "base.yaml"
    base.write_text(yaml.safe_dump({
        "route": {"receiver": "default"}, "receivers": [{"name": "default"}],
        "inhibit_rules": [rule]}), encoding="utf-8")
    out = tmp_path / "out.yaml"
    rc = _main(monkeypatch, tmp_path, "--config-dir", str(config_dir),
               "--output-configmap", "--base-config", str(base), "-o", str(out))
    return rc, out


# ── --output-configmap ──────────────────────────────────────────────────

def test_degraded_base_tenant_rule_is_refused_rc2_nothing_written(
        degraded, monkeypatch, capsys, tmp_path, tenant_dir):
    rc, out = _render(monkeypatch, tmp_path, tenant_dir, _TENANT_RULE)
    err = capsys.readouterr().err
    assert rc == EXIT_CALLER_ERROR, err
    assert not out.exists()
    assert "could NOT be verified" in err
    assert "configmap-rules-platform.yaml not found" in err   # names the cause
    assert "inhibit_rules[0]" in err                          # names the rule
    assert "nothing was written to" in err
    assert "Traceback" not in err


def test_control_same_input_with_the_pack_is_a_real_violation(
        full, monkeypatch, capsys, tmp_path, tenant_dir):
    """Must-fire: the fixture IS a violation the full set catches (rc 1)."""
    rc, out = _render(monkeypatch, tmp_path, tenant_dir, _TENANT_RULE)
    err = capsys.readouterr().err
    assert rc == EXIT_VIOLATION, err
    assert not out.exists()
    assert "CronJobLastRunFailed" in err
    assert "could NOT be verified" not in err


def test_control_degraded_without_tenant_rule_still_renders(
        degraded, monkeypatch, capsys, tmp_path, tenant_dir):
    rc, out = _render(monkeypatch, tmp_path, tenant_dir, _BENIGN_RULE)
    err = capsys.readouterr().err
    assert rc == EXIT_OK, err
    assert out.exists()
    assert "WARN: platform alert identity probe set degraded" in err
    assert "could NOT be verified" not in err


def test_degraded_rule_that_excludes_platform_alerts_still_renders(
        degraded, monkeypatch, capsys, tmp_path, tenant_dir):
    """The fix the violation message itself recommends — `alert_source!="platform"`
    on the target (#1273; `alert_source=""` before it) — cannot reach a
    platform alert whatever the probe set holds, so degradation must not
    refuse it."""
    rule = {**_TENANT_RULE, "target_matchers": [
        *_TENANT_RULE["target_matchers"], 'alert_source!="platform"']}
    rc, out = _render(monkeypatch, tmp_path, tenant_dir, rule)
    err = capsys.readouterr().err
    assert rc == EXIT_OK, err
    assert out.exists()


@pytest.mark.parametrize("matcher, unverifiable", [
    ('alert_source=""', False),
    ('alert_source!="platform"', False),
    ('alert_source="platform"', True),      # pins platform alerts IN
    ('alert_source=~"plat.*"', True),       # still matches platform
    ('severity="critical"', True),          # says nothing about alert_source
])
def test_only_targets_that_reject_platform_are_exempt(
        degraded, matcher, unverifiable):
    rule = {**_TENANT_RULE, "target_matchers": [
        *_TENANT_RULE["target_matchers"], matcher]}
    got = _VALIDATE.find_unverifiable_tenant_triggered_inhibits([rule])
    assert got == ([0] if unverifiable else [])


# ── --apply ─────────────────────────────────────────────────────────────

def _apply(monkeypatch, tmp_path, config_dir, rules):
    render = importlib.import_module("_grar_render")
    existing = {"route": {"receiver": "default"},
                "receivers": [{"name": "default"}], "inhibit_rules": rules}
    calls: list[list[str]] = []

    def fake(argv, *, timeout, stdin_text=None, text=True):
        calls.append(list(argv))
        stdout = (json.dumps({"metadata": {"managedFields": []}, "data": {"alertmanager.yml":
                                       yaml.safe_dump(existing)}})
                  if argv[:2] == ["kubectl", "get"] else "")
        return subprocess.CompletedProcess(argv, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(render, "_run_binary", fake)
    monkeypatch.setattr(render, "kubectl_run", kubectl_from_argv(fake))
    rc = _main(monkeypatch, tmp_path, "--config-dir", str(config_dir),
               "--apply", "--yes")
    return rc, calls


def test_apply_degraded_cluster_tenant_rule_is_refused_rc2(
        degraded, monkeypatch, capsys, tmp_path, tenant_dir):
    rc, calls = _apply(monkeypatch, tmp_path, tenant_dir,
                       [_BENIGN_RULE, _TENANT_RULE])
    err = capsys.readouterr().err
    assert rc == EXIT_CALLER_ERROR, err
    assert "could NOT be verified" in err and "inhibit_rules[1]" in err
    assert "nothing was applied to the cluster" in err
    assert [c[:2] for c in calls] == [["kubectl", "get"]], calls


def test_apply_control_with_the_pack_is_a_real_violation(
        full, monkeypatch, capsys, tmp_path, tenant_dir):
    rc, calls = _apply(monkeypatch, tmp_path, tenant_dir, [_TENANT_RULE])
    err = capsys.readouterr().err
    assert rc == EXIT_VIOLATION, err
    assert "CronJobLastRunFailed" in err
    assert [c[:2] for c in calls] == [["kubectl", "get"]], calls


def test_apply_control_degraded_without_tenant_rule_applies(
        degraded, monkeypatch, capsys, tmp_path, tenant_dir):
    rc, calls = _apply(monkeypatch, tmp_path, tenant_dir, [_BENIGN_RULE])
    err = capsys.readouterr().err
    assert rc == EXIT_OK, err
    assert ["kubectl", "replace"] in [c[:2] for c in calls], calls


def test_merge_exempts_generated_rules_but_not_lookalikes(degraded):
    """Unit level: this run's generated rule and a base rule whose target
    requires `metric_group` are exempt; a hand-written rule that only
    borrows the source-side shape is not. An earlier run's dedup rule kept
    in the base is refused before the probe set is asked (#3899)."""
    render = importlib.import_module("_grar_render")
    routes = importlib.import_module("_grar_routes")
    generated = routes.build_dedup_inhibit_rules(["t2"])[0]
    # an earlier run's dedup rule in the base: a verdict (ValueError, rc 1),
    # never the probe set's "could not verify"
    with pytest.raises(ValueError, match="own severity dedup rule"):
        render.merge_generated(
            {"inhibit_rules": [dict(generated)]}, [], [], [])
    # this run's own generated rule
    render.merge_generated(
        {"inhibit_rules": []}, [], [], [dict(generated)])
    # a base rule that is not dedup-shaped but whose target requires
    # metric_group: no platform alert carries it, so it is exempt
    gated = {"source_matchers": ['tenant=~".+"', 'severity="critical"',
                                 'metric_group=~".+"'],
             "target_matchers": ['tenant=~".+"', 'severity="info"',
                                 'metric_group=~".+"'],
             "equal": ["tenant", "metric_group"]}
    render.merge_generated({"inhibit_rules": [gated]}, [], [], [])
    lookalike = {"source_matchers": ['tenant=~".+"', 'metric_group=~".+"'],
                 "target_matchers": ['alertname="CronJobLastRunFailed"']}
    with pytest.raises(_VALIDATE.PlatformProbeSetUnverifiable):
        render.merge_generated(
            {"inhibit_rules": [lookalike]}, [], [], [])


# ── --validate ──────────────────────────────────────────────────────────

_SUMMARY = "Probe set: DEGRADED to the 6-entry built-in fallback"


def test_validate_degraded_keeps_rc_and_prints_one_summary_line(
        degraded, monkeypatch, capsys, tmp_path, tenant_dir):
    rc = _main(monkeypatch, tmp_path, "--config-dir", str(tenant_dir),
               "--validate")
    out = capsys.readouterr().out
    assert rc == EXIT_OK
    assert out.count(_SUMMARY) == 1, out
    assert "OK: all configs valid" in out


def test_validate_control_full_set_has_no_summary_line(
        full, monkeypatch, capsys, tmp_path, tenant_dir):
    rc = _main(monkeypatch, tmp_path, "--config-dir", str(tenant_dir),
               "--validate")
    out = capsys.readouterr().out
    assert rc == EXIT_OK
    assert "Probe set:" not in out, out


# ── the predicate itself ────────────────────────────────────────────────

def test_every_degradation_cause_counts(monkeypatch, tmp_path):
    """Not found, unreadable, no platform alert — and a readable pack not."""
    _fresh_cache(monkeypatch)
    assert not _VALIDATE.probe_set_is_degraded()
    for body in (None, "kind: ConfigMap\ndata: {r: ': : :'}\n",
                 "kind: ConfigMap\ndata: {r: 'groups: []'}\n"):
        _fresh_cache(monkeypatch)
        if body is None:
            monkeypatch.setattr(_VALIDATE, "_find_platform_rules_configmap",
                                lambda: None)
        else:
            p = tmp_path / "pack.yaml"
            p.write_text(body, encoding="utf-8")
            monkeypatch.setattr(_VALIDATE, "_find_platform_rules_configmap",
                                lambda p=p: p)
        assert _VALIDATE.probe_set_is_degraded(), body
        assert _VALIDATE.probe_set_degraded_reason(), body


# ── review follow-ups ───────────────────────────────────────────────────

def test_degraded_base_copy_of_a_generated_rule_is_a_dedup_refusal(
        degraded, monkeypatch, capsys, tmp_path, tenant_dir):
    """A base that carries the generator's dedup shape (the repo's k8s base
    did, as per-tenant copies, until #3899) is refused as a dedup rule in
    the base — rc 1, a verdict — not as "could not verify" (rc 2)."""
    copy = {"source_matchers": ['severity="critical"', 'metric_group=~".+"',
                                'tenant="t1"'],
            "target_matchers": ['severity="warning"', 'metric_group=~".+"',
                                'tenant="t1"'],
            "equal": ["metric_group"]}
    rc, out = _render(monkeypatch, tmp_path, tenant_dir, copy)
    err = capsys.readouterr().err
    assert rc == EXIT_VIOLATION, err
    assert not out.exists()
    assert "own severity dedup rule" in err
    assert "could NOT be verified" not in err


def test_degraded_base_metric_group_gated_rule_still_renders(
        degraded, monkeypatch, capsys, tmp_path, tenant_dir):
    """A base rule whose target requires `metric_group` but is no dedup rule
    must not be refused: no platform alert carries `metric_group` — the same
    reason the generated rule is exempt."""
    rule = {"source_matchers": ['severity="critical"', 'metric_group=~".+"',
                                'tenant=~".+"'],
            "target_matchers": ['severity="info"', 'metric_group=~".+"',
                                'tenant=~".+"'],
            "equal": ["tenant", "metric_group"]}
    rc, out = _render(monkeypatch, tmp_path, tenant_dir, rule)
    err = capsys.readouterr().err
    assert rc == EXIT_OK, err
    assert out.exists()


def test_a_verdict_that_needs_no_probe_set_outranks_could_not_verify(
        degraded, monkeypatch, capsys, tmp_path, tenant_dir):
    """Ungated `equal:` under --strict is rc 1 whatever the probe set holds,
    so it must be reported instead of the rc 2 "could not verify"."""
    rule = {"source_matchers": ['tenant=~".+"', 'severity="critical"'],
            "target_matchers": ['alertname="NoSuchAlert"'],
            "equal": ["cluster"]}
    base = tmp_path / "base.yaml"
    base.write_text(yaml.safe_dump({
        "route": {"receiver": "default"}, "receivers": [{"name": "default"}],
        "inhibit_rules": [rule]}), encoding="utf-8")
    rc = _main(monkeypatch, tmp_path, "--config-dir", str(tenant_dir),
               "--output-configmap", "--base-config", str(base),
               "-o", str(tmp_path / "out.yaml"), "--strict")
    err = capsys.readouterr().err
    assert rc == EXIT_VIOLATION, err
    assert "could NOT be verified" not in err


def test_explain_route_trace_does_not_traceback_when_unverifiable(
        degraded, monkeypatch, capsys, tmp_path, tenant_dir):
    """explain_route assembles with the operator's --base-config too; the
    rc-2 refusal must reach it as a WARN, like the generator's other
    refusals, not as an uncaught exception."""
    explain = importlib.import_module("explain_route")
    base = tmp_path / "base.yaml"
    base.write_text(yaml.safe_dump({
        "route": {"receiver": "default"}, "receivers": [{"name": "default"}],
        "inhibit_rules": [_TENANT_RULE]}), encoding="utf-8")
    monkeypatch.setenv("PATH", str(tmp_path))
    try:
        explain.main(["--config-dir", str(tenant_dir), "--trace",
                      "--tenant", "t1", "--alertname", "X",
                      "--base-config", str(base)])
    except SystemExit:
        pass
    err = capsys.readouterr().err
    assert "cannot verify this config" in err


def test_no_shipped_platform_alert_can_carry_metric_group():
    """The `metric_group` exemption rests on one fact about the shipped pack:
    no platform alert carries that label at fire time. Pin it, so a platform
    rule that labels it, groups `by (… metric_group …)`, or reads `ALERTS`
    (whose series pass tenant alerts' `metric_group` through) turns this red
    before the exemption silently becomes a bypass (CodeRabbit on #2821).

    ⚠️ Not exhaustive: an unaggregated expr over some other series that
    carries `metric_group` would also pass it through. No platform expr reads
    such a series today; this test cannot prove none ever will.
    """
    import re
    from pathlib import Path
    pack = (Path(__file__).resolve().parents[2] / "k8s" / "03-monitoring"
            / "configmap-rules-platform.yaml")
    grouped = re.compile(r"\bby\s*\([^)]*\bmetric_group\b")
    reads_alerts = re.compile(r"\bALERTS\b")
    checked, offenders = 0, []
    import _lib_consumer_read  # noqa: PLC0415  (#3206: as Prometheus reads it)
    for rule_file in _lib_consumer_read.require_read(
            _lib_consumer_read.manifest_rule_file_results([pack])):
        if rule_file.kind != "ConfigMap":
            continue
        for group in rule_file.groups:
            for rule in group.get("rules") or []:
                labels = rule.get("labels") or {}
                if "alert" not in rule or labels.get(
                        "alert_source") != "platform":
                    continue
                checked += 1
                expr = str(rule.get("expr", ""))
                if ("metric_group" in labels or grouped.search(expr)
                        or reads_alerts.search(expr)):
                    offenders.append(rule["alert"])
    assert checked >= len(_VALIDATE.PLATFORM_ALERT_IDENTITY_LABELS)
    assert offenders == [], offenders


# ── #1533 §3–4: a pack that is only partly read ─────────────────────────

def _pack_copy(tmp_path, mutate_body=None, mutate_cm=None):
    """A copy of the shipped pack with its first rules file mutated."""
    import copy
    from pathlib import Path
    src = (Path(__file__).resolve().parents[2] / "k8s" / "03-monitoring"
           / "configmap-rules-platform.yaml")
    docs = [d for d in yaml.safe_load_all(src.read_text(encoding="utf-8")) if d]
    cm = copy.deepcopy(next(d for d in docs if d.get("kind") == "ConfigMap"))
    key = next(iter(cm["data"]))
    body = yaml.safe_load(cm["data"][key])
    if mutate_body:
        mutate_body(body)
    cm["data"][key] = yaml.safe_dump(body, sort_keys=False)
    if mutate_cm:
        mutate_cm(cm)
    out = tmp_path / "configmap-rules-platform.yaml"
    out.write_text(yaml.safe_dump(cm, sort_keys=False), encoding="utf-8")
    return out


def _use_pack(monkeypatch, path):
    _fresh_cache(monkeypatch)
    monkeypatch.setattr(_VALIDATE, "_find_platform_rules_configmap",
                        lambda: path)


def _strip_marker(body, alertname):
    for group in body["groups"]:
        for rule in group["rules"]:
            if rule.get("alert") == alertname:
                rule["labels"].pop("alert_source")


_FALLBACK_NAMES = {d["alertname"]
                   for d in _VALIDATE.PLATFORM_ALERT_IDENTITY_LABELS}

def _group1_in_a_refused_second_file(cm):
    """Move group 1 into a second data key whose file Prometheus refuses (a
    group that is not a mapping beside it): the first file still loads."""
    key = next(iter(cm["data"]))
    body = yaml.safe_load(cm["data"][key])
    moved = body["groups"].pop(1)
    cm["data"][key] = yaml.safe_dump(body, sort_keys=False)
    cm["data"]["extra.yaml"] = yaml.safe_dump({"groups": [moved, "oops"]}, sort_keys=False)


# #3206: inside ONE rule file, a malformed element makes Prometheus' rule
# loader refuse the whole file — none of its alerts load. So these shapes no
# longer read "partly": the file is unread, and with the shipped pack's one
# rules file that is the fallback constant (`test_a_file_prometheus_refuses_…`).
_WHOLE_FILE_REFUSED = {
    "group0-not-mapping": dict(
        mutate_body=lambda b: b["groups"].__setitem__(0, "oops")),
    "group1-not-mapping": dict(
        mutate_body=lambda b: b["groups"].__setitem__(1, "oops")),
    # index 1: index 0 is Watchdog, which is skipped legitimately anyway
    "one-rule-not-mapping": dict(
        mutate_body=lambda b: b["groups"][0]["rules"].__setitem__(1, "oops")),
    "rules-not-a-list": dict(
        mutate_body=lambda b: b["groups"][0].__setitem__("rules", "oops")),
    "rule-with-neither-alert-nor-record": dict(
        mutate_body=lambda b: b["groups"][0]["rules"][1].__setitem__(
            "alrt", b["groups"][0]["rules"][1].pop("alert"))),
}

_PARTIAL_SHAPES = {
    "group1-in-a-refused-second-file": dict(mutate_cm=_group1_in_a_refused_second_file),
    "undecodable-binarydata-key": dict(
        mutate_cm=lambda c: c.setdefault("binaryData", {}).__setitem__(
            "extra.yaml", "!!not base64!!")),
    # a SECOND data key, so the first still yields alerts (partial, not empty)
    "extra-rules-file-not-a-mapping": dict(
        mutate_cm=lambda c: c["data"].__setitem__("extra.yaml", "- a\n- b\n")),
    "extra-rules-file-groups-not-a-list": dict(
        mutate_cm=lambda c: c["data"].__setitem__("extra.yaml",
                                                  "groups: oops\n")),
    "extra-rules-file-not-valid-yaml": dict(
        mutate_cm=lambda c: c["data"].__setitem__("extra.yaml", "groups: [\n")),
    # well-formed, so only the fallback-names check can see it
    "marker-removed-from-a-fallback-alert": dict(
        mutate_body=lambda b: _strip_marker(b, "ThresholdExporterDown")),
}


@pytest.mark.parametrize("shape", sorted(_PARTIAL_SHAPES))
def test_a_partly_read_pack_is_degraded_and_keeps_what_it_read(
        monkeypatch, capsys, tmp_path, shape):
    """Each shape used to drop alerts with no warning and no degraded flag
    (measured: one broken group took 45 identities to 9). Now the set is
    flagged, warned about once, and is what was read ∪ the fallback (P1)."""
    path = _pack_copy(tmp_path, **_PARTIAL_SHAPES[shape])
    _use_pack(monkeypatch, path)
    ids = _VALIDATE.platform_alert_identities()
    assert _VALIDATE.probe_set_is_degraded(), shape
    assert "partially read" in _VALIDATE.probe_set_degraded_reason()
    names = {d["alertname"] for d in ids}
    assert _FALLBACK_NAMES <= names
    # what was read is kept: more than the fallback alone
    assert len(ids) > len(_VALIDATE.PLATFORM_ALERT_IDENTITY_LABELS)
    err = capsys.readouterr().err
    assert err.count("probe set is INCOMPLETE") == 1, err


@pytest.mark.parametrize("shape", sorted(_WHOLE_FILE_REFUSED))
def test_a_file_prometheus_refuses_is_wholly_unread(monkeypatch, capsys, tmp_path, shape):
    """#3206: the rules file is read the way Prometheus' rule loader reads it;
    one malformed element and the loader refuses the file, so none of its
    alerts is in the set. The shipped pack holds one rules file: the set is
    the fallback constant, degraded, and the warning names the refusal."""
    path = _pack_copy(tmp_path, **_WHOLE_FILE_REFUSED[shape])
    _use_pack(monkeypatch, path)
    assert (_VALIDATE.platform_alert_identities()
            is _VALIDATE.PLATFORM_ALERT_IDENTITY_LABELS), shape
    assert _VALIDATE.probe_set_is_degraded()
    reason = _VALIDATE.probe_set_degraded_reason()
    assert "rule loader refuses" in reason and "platform-alert.yml" in reason, reason


def test_control_an_intact_copy_is_not_degraded(monkeypatch, capsys,
                                                tmp_path):
    """Must not fire on the shipped pack itself (re-serialised the same way)."""
    _use_pack(monkeypatch, _pack_copy(tmp_path))
    assert not _VALIDATE.probe_set_is_degraded()
    assert "INCOMPLETE" not in capsys.readouterr().err


def test_control_a_recording_rule_is_not_a_malformed_skip(monkeypatch,
                                                          tmp_path):
    """Recording rules (no `alert`) are skipped by design, not counted."""
    path = _pack_copy(tmp_path, mutate_body=lambda b: b["groups"][0][
        "rules"].append({"record": "x:y:rate5m", "expr": "rate(x[5m])"}))
    _use_pack(monkeypatch, path)
    assert not _VALIDATE.probe_set_is_degraded()


def test_a_pack_with_no_platform_alert_falls_back_and_says_so(
        monkeypatch, capsys, tmp_path):
    """#1533 §4: the "yielded no platform alert" branch had no test (removing
    its warn left every test green). Pinned: fallback constant, degraded,
    and the warn names the cause."""
    def strip_all(body):
        for group in body["groups"]:
            for rule in group["rules"]:
                (rule.get("labels") or {}).pop("alert_source", None)
    _use_pack(monkeypatch, _pack_copy(tmp_path, mutate_body=strip_all))
    assert (_VALIDATE.platform_alert_identities()
            is _VALIDATE.PLATFORM_ALERT_IDENTITY_LABELS)
    assert _VALIDATE.probe_set_is_degraded()
    assert "yielded no platform alert" in capsys.readouterr().err


def test_a_partly_read_pack_still_refuses_an_unverifiable_render(
        monkeypatch, capsys, tmp_path, tenant_dir):
    """P1 reaches the #2821 refusal: a partial set is degraded, so an
    operator-supplied tenant-triggered rule it cannot vouch for is rc 2."""
    pack_dir = tmp_path / "pack"
    pack_dir.mkdir()
    path = _pack_copy(pack_dir, **_PARTIAL_SHAPES["group1-in-a-refused-second-file"])
    _use_pack(monkeypatch, path)
    # Targets an alert that lives only in the unread group and is not in the
    # fallback — the one the partial set cannot see. (A target in the part
    # that WAS read is a real violation, rc 1, and outranks this.)
    rule = {"source_matchers": ['tenant=~".+"', 'severity="critical"'],
            "target_matchers": ['alertname="FederationAuditPipelineSilent"']}
    rc, out = _render(monkeypatch, tmp_path, tenant_dir, rule)
    err = capsys.readouterr().err
    assert rc == EXIT_CALLER_ERROR, err
    assert not out.exists()
    assert "partially read" in err


def test_validate_says_the_set_was_only_partly_read(monkeypatch, capsys,
                                                    tmp_path, tenant_dir):
    pack_dir = tmp_path / "pack"
    pack_dir.mkdir()
    _use_pack(monkeypatch, _pack_copy(
        pack_dir, **_PARTIAL_SHAPES["group1-in-a-refused-second-file"]))
    rc = _main(monkeypatch, tmp_path, "--config-dir", str(tenant_dir),
               "--validate")
    out = capsys.readouterr().out
    assert rc == EXIT_OK
    assert out.count("Probe set: DEGRADED, shipped platform alert "
                     "identities only partly read") == 1, out
