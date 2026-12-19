"""`matches` judges a pattern's ReDoS guard once, not per evaluation
(da-tools refactor W4).

`_evaluate_operator` asks `_regex_refusal` (in `_lib_policy_rules`) on every `matches` evaluation —
every tenant, every element of a list field — for rules built without the
load-time check too, and the answer is a function of the pattern alone. It
parsed the pattern each time (~15µs against ~1µs for the search). These pin
one judgement per pattern, and that a refused pattern still never matches.

Tenant ids are fixture names (AGENTS.md NN-tenant-agnostic).
"""
from __future__ import annotations

import pytest

import _lib_policy_rules as rules_lib  # noqa: E402
import policy_engine as pe  # noqa: E402


@pytest.fixture
def judged(monkeypatch):
    """How many times a pattern is parsed for the guard."""
    pe._regex_refusal.cache_clear()
    calls = []
    # The guard lives with the rule loading (W3a); patch it where it is read.
    assert pe._regex_refusal is rules_lib._regex_refusal
    real = rules_lib._has_nested_repeat
    monkeypatch.setattr(rules_lib, "_has_nested_repeat", lambda p: calls.append(p) or real(p))
    yield calls
    pe._regex_refusal.cache_clear()


def test_a_pattern_is_judged_once_for_every_tenant(judged):
    rules = pe.rules_from_policy_data({"policies": [{
        "name": "owner-team", "target": "_metadata.owner", "operator": "matches",
        "value": "^team-[a-z]+$"}]})
    for i in range(40):
        owner = "team-a" if i % 2 else "nobody"
        got = pe.evaluate_rule(rules[0], f"t{i}", {"_metadata": {"owner": owner}})
        assert len(got) == (0 if i % 2 else 1)
    # The load-time check judged it; the 40 evaluations reused that.
    assert judged == ["^team-[a-z]+$"]


def test_a_rule_built_directly_is_still_guarded(judged):
    rule = pe.PolicyRule(name="r", description="", target="_metadata.owner",
                         operator="matches", value="^(a+)+$")
    for _ in range(5):
        assert pe._evaluate_operator("matches", "aaaa", rule.value) is False
    assert pe._regex_refusal("^(a+)+$") is not None
    assert len(judged) <= 1   # the textual check refuses it before any parse
