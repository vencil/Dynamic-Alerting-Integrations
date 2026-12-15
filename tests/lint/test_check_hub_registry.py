"""Unit tests for check_hub_registry.py.

The lint checks what the Hub reads from docs/assets/tool-registry.yaml:
en/zh texts and tags, no internal-code tags, known icons, a Hub section per
public journey phase, and three public, visible tasks, a glyph icon and a
name other than ``all`` per role entry.
"""
from __future__ import annotations

import copy
import os
import subprocess
import sys

import pytest

_TOOLS_DIR = os.path.join(
    os.path.dirname(__file__), "..", "..", "scripts", "tools", "lint"
)
sys.path.insert(0, _TOOLS_DIR)

import check_hub_registry as chr_  # noqa: E402

HUB = "".join(
    f'<div id="{p}-cards"></div>' for p in chr_.PUBLIC_PHASES
) + "<style>.card-icon.cli {} .card-icon.chart {}</style>"


def _tool(key, audience=("tenant",), phase="configure", **over):
    tool = {
        "key": key,
        "title": {"en": key, "zh": key + "（中）"},
        "file": f"tools/portal/src/interactive/tools/{key}.jsx",
        "audience": list(audience),
        "icon": "cli",
        "tags": {"en": ["yaml"], "zh": ["YAML"]},
        "desc": {"en": "does it", "zh": "做它"},
        "journey_phase": phase,
        "appears_in": [],
    }
    tool.update(over)
    return tool


def _registry():
    return {
        "tools": [_tool("a"), _tool("b"), _tool("c"), _tool("ops", ("maintainer",), "internal")],
        "icons": {"cli": "⌨️", "chart": "📈"},
        "roles": [{
            "role": "tenant",
            "icon": "👥",
            "title": {"en": "Tenant", "zh": "租戶"},
            "desc": {"en": "Owns tenants", "zh": "負責租戶"},
            "audience": ["tenant"],
            "tasks": [{"tool": k, "label": {"en": k, "zh": k}} for k in ("a", "b", "c")],
        }],
    }


def _issues(reg, hub=HUB):
    return chr_.check(reg, hub)


def test_live_registry_is_clean():
    result = subprocess.run(
        [sys.executable, os.path.join(_TOOLS_DIR, "check_hub_registry.py")],
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_the_fixture_is_clean():
    assert _issues(_registry()) == []


@pytest.mark.parametrize("mutate, expect", [
    (lambda r: r["tools"][0].update(hub_section="advanced"), "hub_section have no reader"),
    (lambda r: r.update(sections=[]), "top-level key(s) sections"),
    (lambda r: r["tools"][0]["title"].pop("zh"), "`title` needs a non-empty `en` and `zh`"),
    (lambda r: r["tools"][0]["desc"].update(zh=" "), "`desc` needs a non-empty `en` and `zh`"),
    (lambda r: r["tools"][0].update(tags=["yaml"]), "`tags` must be {en: [...], zh: [...]}"),
    (lambda r: r["tools"][0]["tags"]["en"].append("lint"), "translate each tag"),
    (lambda r: r["tools"][0]["tags"].update(en=["c-3"], zh=["c-3"]), "tag 'c-3' is an internal code"),
    (lambda r: r["tools"][0]["tags"].update(en=["ADR-024"], zh=["x"]), "tag 'ADR-024' is an internal code"),
    (lambda r: r["tools"][0]["tags"].update(en=["s6b"], zh=["x"]), "tag 's6b' is an internal code"),
    (lambda r: r["tools"][0].update(icon="gear"), "icon 'gear' is not a key of `icons:`"),
    (lambda r: r["icons"].update(gear="⚙️"), "icon 'gear' has no `.card-icon.gear` style"),
    (lambda r: r["tools"][0].update(journey_phase="advanced"), "journey_phase 'advanced' is none of"),
    (lambda r: r["roles"][0]["tasks"].pop(), "needs exactly 3 `tasks`"),
    (lambda r: r["roles"][0]["tasks"][0].update(tool="nope"), "task tool 'nope' is not a registry tool"),
    (lambda r: r["roles"][0]["tasks"][0].update(tool="ops"), "task tool 'ops' is internal"),
    (lambda r: r["tools"][0].update(audience=["platform"]), "task tool 'a' has audience ['platform']"),
    (lambda r: r["roles"][0]["tasks"][2].update(tool="a"), "task tool 'a' listed twice"),
    (lambda r: r["roles"][0]["tasks"][0]["label"].pop("zh"), "task 'a' `label` needs"),
    (lambda r: r["roles"][0].update(role="Tenant"), "`role` must be a lowercase name"),
    (lambda r: r["roles"].append(copy.deepcopy(r["roles"][0])), "duplicate role"),
    # ?role=all is the Hub's "every tool" view (#4839): a role so named is unreachable
    (lambda r: r["roles"][0].update(role="all"), "`role` 'all' is reserved"),
    # the wizard's role card shows the icon; it comes from the registry only (#4839)
    (lambda r: r["roles"][0].pop("icon"), "`icon` must be one short glyph"),
    (lambda r: r["roles"][0].update(icon=" "), "`icon` must be one short glyph"),
    (lambda r: r["roles"][0].update(icon="tenant"), "`icon` must be one short glyph"),
    (lambda r: r["roles"][0].update(icon="⚙️⚙️⚙️"), "`icon` must be one short glyph"),
    # a mapping would be iterated as its keys and check no tool at all
    (lambda r: r.update(tools={t["key"]: t for t in r["tools"]}), "`tools:` must be a list, not dict"),
])
def test_each_violation_is_named(mutate, expect):
    reg = _registry()
    mutate(reg)
    issues = _issues(reg)
    assert any(expect in i for i in issues), issues


@pytest.mark.parametrize("icon", ["1\ufe0f\u20e3", "#\ufe0f\u20e3", "1\u20e3", "👥"])
def test_a_keycap_or_emoji_icon_passes(icon):
    reg = _registry()
    reg["roles"][0]["icon"] = icon
    assert _issues(reg) == []


@pytest.mark.parametrize("icon", ["cli", "1", "1\ufe0f\u20e3x", "1\u20e32\u20e3"])
def test_an_icon_with_a_name_outside_a_keycap_is_named(icon):
    reg = _registry()
    reg["roles"][0]["icon"] = icon
    assert any("`icon` must be one short glyph" in i for i in _issues(reg))


def test_a_tag_that_merely_looks_coded_passes():
    reg = _registry()
    reg["tools"][0]["tags"] = {"en": ["MTTR", "dry-run", "ci-cd"], "zh": ["MTTR", "試跑", "CI/CD"]}
    assert _issues(reg) == []


def test_a_public_phase_without_a_hub_section_is_named():
    assert any("journey_phase 'monitor'" in i for i in _issues(_registry(), HUB.replace('id="monitor-cards"', "")))
