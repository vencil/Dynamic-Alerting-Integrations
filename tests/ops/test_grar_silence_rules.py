"""The silence inhibit rules (ADR-103) are the route generator's, in every output.

Before, they were written by hand into the source config, and a source
without them produced a config in which no tenant's silence did anything:
`--strict` passed and nothing said so. `_grar_routes.build_silence_inhibit_rules`
is the one definition; the two configs that are loaded without the generator
(k8s reference base, try-local) are held equal to it here.
"""
from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

import _grar_render as render
from _grar_routes import build_silence_inhibit_rules, generate_inhibit_rules, is_silence_rule
from _grar_validate import _normalised_rule

_REPO = Path(__file__).resolve().parents[2]
SILENCE = build_silence_inhibit_rules()
BASE = {"route": {"receiver": "default"}, "receivers": [{"name": "default"}]}


def _merged(rules: "list[dict] | None" = None, dedup: "list[dict] | None" = None) -> list[dict]:
    base = copy.deepcopy(BASE)
    if rules is not None:
        base["inhibit_rules"] = rules
    return render.merge_generated(base, [], [], dedup, strict=True)["inhibit_rules"]


def _without(rule: dict, *dropped: str) -> dict:
    return {k: [m for m in v if m not in dropped] for k, v in rule.items()}


def test_a_source_without_them_still_gets_all_three():
    assert _merged() == SILENCE
    assert _merged([]) == SILENCE


def test_a_source_that_copied_them_gets_each_once():
    dedup, _ = generate_inhibit_rules({"ta": "enable"})
    assert _merged(copy.deepcopy(SILENCE), dedup) == SILENCE + dedup


@pytest.mark.parametrize("old", [
    # v2.9.0: no presence gate, no migrated gate, the old platform exclusion
    {"source_matchers": ['alertname="TenantSilentWarning"'],
     "target_matchers": ['severity="warning"', 'alert_source=""'], "equal": ["tenant"]},
    # before the platform exclusion was required on this one
    _without(SILENCE[2], 'alert_source!="platform"'),
    # before migrated alerts (#4355)
    _without(SILENCE[1], 'da_migrated=""'),
    # legacy form, other spelling
    {"source_match": {"alertname": "TenantSilentCritical"},
     "target_match": {"severity": "critical"}, "equal": ["tenant"]},
])
def test_an_older_copy_is_replaced_not_added_to(old):
    assert is_silence_rule(old)
    assert _merged([old]) == SILENCE


@pytest.mark.parametrize("own", [
    {"source_matchers": ['alertname="NodeDown"', 'da_migrated=""'],
     "target_matchers": ['severity="warning"', 'node=~".+"', 'alert_source!="platform"'],
     "equal": ["node"]},
    # one tenant's silence, narrowed: says more than the platform's
    {**SILENCE[0], "target_matchers": [*SILENCE[0]["target_matchers"], 'team="x"']},
    {**SILENCE[0], "source_matchers": [*SILENCE[0]["source_matchers"], 'tenant="ta"']},
    # another target severity
    {**SILENCE[0], "target_matchers": ['severity="info"', 'tenant=~".+"',
                                       'alert_source!="platform"']},
])
def test_the_operators_own_rule_is_kept_and_comes_first(own):
    assert not is_silence_rule(own)
    assert _merged([own]) == [own, *SILENCE]


def test_the_dedup_rules_are_not_silence_rules():
    dedup, _ = generate_inhibit_rules({"ta": "enable", "tb": "disable"})
    assert [is_silence_rule(r) for r in dedup] == [False, False]


def test_the_k8s_reference_base_holds_exactly_the_generators_rules():
    """`kubectl apply -f k8s/03-monitoring` loads this file as it is."""
    cm = yaml.safe_load((_REPO / "k8s/03-monitoring/configmap-alertmanager.yaml")
                        .read_text(encoding="utf-8"))
    assert yaml.safe_load(cm["data"]["alertmanager.yml"])["inhibit_rules"] == SILENCE


def test_try_local_silences_as_the_generator_does():
    """try-local runs no route generator. Its demo has no custom alert, so it
    holds the two Silent Mode rules only."""
    rules = yaml.safe_load((_REPO / "try-local/alertmanager.yml")
                           .read_text(encoding="utf-8"))["inhibit_rules"]
    assert ([_normalised_rule(r) for r in rules if is_silence_rule(r)]
            == [_normalised_rule(r) for r in SILENCE[:2]])


def test_each_sentinel_is_an_alert_the_rule_packs_fire():
    """A renamed sentinel would leave the rule waiting for nothing."""
    text = "".join(p.read_text(encoding="utf-8") for p in (
        _REPO / "rule-packs/rule-pack-operational.yaml",
        _REPO / "rule-packs/recipes/examples/rule-pack-custom-alerts.yaml"))
    for rule in SILENCE:
        name = rule["source_matchers"][0].split('"')[1]
        assert f"- alert: {name}\n" in text, name
