"""Tests for scripts/tools/lint/check_alert_for_floor.py (#5089)."""

from __future__ import annotations

import pytest

import _lint_exemptions
import check_alert_for_floor as lint
import check_critical_tier_twins as twins

PACK = "rule-packs/rule-pack-redis.yaml"


def _alert(name: str, expr: str, for_: "str | None") -> twins.Rule:
    return twins.Rule(file=PACK, group="g", kind="alert", name=name, expr=expr, for_=for_,
                      annotations={"summary": f"about {name}"})


def _record(name: str, expr: str) -> twins.Rule:
    return twins.Rule(file=PACK, group="g", kind="record", name=name, expr=expr)


@pytest.mark.parametrize("text, want", [
    (None, 0), ("0s", 0), ("0", 0), ("30s", 30), ("1m", 60), ("1m30s", 90), ("1h", 3600),
    ("500ms", 0.5), ("1d", 86400),
])
def test_seconds(text, want):
    assert lint.seconds(text) == want


@pytest.mark.parametrize("text", ["", "x", "1", "1m x", "-1m"])
def test_seconds_refuses_what_is_not_a_duration(text):
    if text == "":  # an absent `for`
        assert lint.seconds(text) == 0
        return
    with pytest.raises(ValueError):
        lint.seconds(text)


THRESHOLD = "a > on(tenant) tenant:alert_threshold:k"


@pytest.mark.parametrize("expr, for_, floor", [
    ("up == 0", None, 60),
    ("up == 0", "59s", 60),
    ("up == 0", "1m", None),
    (THRESHOLD, "1m", 120),
    (THRESHOLD, "1m59s", 120),
    (THRESHOLD, "2m", None),
    ("a > on(tenant, version) tenant_version:alert_threshold:k", "1m", 120),
    ("a > on(tenant) tenant:alert_threshold:k_critical", "1m", 120),
])
def test_floor(expr, for_, floor):
    got = lint.below_floor([_alert("A", expr, for_)])
    assert [f for _, f, _ in got] == ([] if floor is None else [floor])


def test_a_threshold_read_through_records_counts():
    rules = [_record("pack:mid", THRESHOLD), _record("pack:core", "pack:mid > 0"),
             _alert("A", "pack:core", "1m")]
    assert [(r.name, floor) for r, floor, _ in lint.below_floor(rules)] == [("A", 120)]


def test_an_unjudgeable_threshold_reference_is_an_error():
    with pytest.raises(ValueError):
        lint.below_floor([_alert("A", '{__name__=~"tenant:alert_threshold:.+"} > 0', "5m")])


@pytest.mark.parametrize("rel, want", [
    (PACK, True),
    ("rule-packs/rule-pack-platform.yaml", False),       # not a tenant pack
    ("rule-packs/rule-pack-custom-alerts.yaml", False),  # compiled
    ("rule-packs/threshold-registry.yaml", False),
])
def test_in_exemption_scope(rel, want):
    assert lint.in_exemption_scope(rel) is want


def _main(monkeypatch, rules, entries) -> int:
    real = _lint_exemptions.LintExemptions
    monkeypatch.setattr(lint, "LintExemptions",
                        lambda name, **kw: real(name, entries=entries, **kw))
    monkeypatch.setattr(lint.twins, "collect_rules", lambda root: rules)
    monkeypatch.setattr("sys.argv", ["check_alert_for_floor.py", "--ci"])
    return lint.main()


@pytest.mark.parametrize("match", ["- alert: Short", "about Short"])
def test_an_exemption_excuses_its_alert_and_a_stale_one_fails(monkeypatch, capsys, match):
    entry = _lint_exemptions.Exemption(lint="alert-for-floor", path=PACK, match=match,
                                       reason="test")
    short = [_alert("Short", "up == 0", "15s")]
    assert _main(monkeypatch, short, [entry]) == 0
    assert _main(monkeypatch, short, []) == 1
    assert "Short: `for: 15s`" in capsys.readouterr().err
    assert _main(monkeypatch, [_alert("Short", "up == 0", "1m")], [entry]) == 1
    assert "no longer match" in capsys.readouterr().err


def test_the_repository_meets_the_floor(monkeypatch):
    monkeypatch.setattr("sys.argv", ["check_alert_for_floor.py", "--ci"])
    assert lint.main() == 0
