"""`_lib_i18n`：CLI 語言、文字表的單一形狀與單一查法。

文字表一律是 text id → ``{"zh": ..., "en": ...}``，用 `lookup`／`in_lang` 讀。
這裡守三件事：查法本身；各工具的表都是這個形狀、每句都有兩種語言；工具以
字面 id 問的每一句，表裡都有（`lookup` 對缺的 id 是 KeyError，不再把 id
本身當文字印出來）。
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

import _lib_i18n as li

TOOLS = Path(__file__).resolve().parents[2] / "scripts" / "tools"

#: 工具 → 它的文字表名稱，與以字面 id 查表的函式名（None：只經 in_lang 取 h[...]）。
TABLES = {
    "ops/alert_correlate.py": ("_HELP", None),
    "ops/diagnose.py": ("_HELP", "_h"),
    "ops/drift_detect.py": ("_HELP", None),
    "ops/explain_keys.py": ("_HELP", None),
    "ops/explain_route.py": ("_HELP", "_h"),
    "ops/init_project.py": ("_HELP", "_h"),
    "ops/migrate_builtin_defaults.py": ("_HELP", "_h"),
    "ops/migrate_credentials.py": ("_HELP", None),
    "ops/migrate_to_operator.py": ("_HELP", None),
    "ops/notification_tester.py": ("_HELP", None),
    "ops/operator_check.py": ("STRINGS", "i18n"),
    "ops/operator_generate.py": ("_HELP", None),
    "ops/policy_opa_bridge.py": ("_HELP", None),
    "ops/runtime_audit.py": ("STRINGS", "i18n"),
    "ops/scaffold_tenant.py": ("_HELP", "_h"),
    "ops/threshold_recommend.py": ("_HELP", None),
    "ops/validate_config.py": ("_HELP", "_h"),
}


def test_lookup_and_in_lang():
    table = {"a": {"zh": "甲", "en": "A"}, "b": {"en": "B"}}
    assert li.lookup(table, "a", "zh") == "甲"
    assert li.lookup(table, "a", "fr") == "A"     # 沒有的語言讀 en
    assert li.lookup(table, "b", "zh") == "B"
    with pytest.raises(KeyError):
        li.lookup(table, "c", "en")
    assert li.in_lang(table, "zh") == {"a": "甲", "b": "B"}


def _table_node(tree: ast.Module, name: str) -> ast.Dict:
    for n in tree.body:
        target = n.targets[0] if isinstance(n, ast.Assign) else getattr(n, "target", None)
        if isinstance(target, ast.Name) and target.id == name:
            assert isinstance(n.value, ast.Dict), name
            return n.value
    raise AssertionError(f"no top-level {name}")


@pytest.mark.parametrize("rel", sorted(TABLES))
def test_the_table_is_key_major_with_both_languages(rel):
    name, _ = TABLES[rel]
    table = _table_node(ast.parse((TOOLS / rel).read_text(encoding="utf-8")), name)
    for key, entry in zip(table.keys, table.values):
        k = ast.literal_eval(key)
        assert isinstance(entry, ast.Dict), f"{rel} {name}[{k!r}]: 不是 {{'zh': ..., 'en': ...}}"
        langs = sorted(ast.literal_eval(x) for x in entry.keys)
        assert langs == ["en", "zh"], f"{rel} {name}[{k!r}]: 語言是 {langs}"


@pytest.mark.parametrize("rel", sorted(r for r, (_, fn) in TABLES.items() if fn))
def test_every_literal_id_asked_for_is_in_the_table(rel):
    name, fn = TABLES[rel]
    tree = ast.parse((TOOLS / rel).read_text(encoding="utf-8"))
    have = {ast.literal_eval(k) for k in _table_node(tree, name).keys}
    asked = {n.args[0].value for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == fn
             and n.args and isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str)}
    assert asked, f"{rel}: 找不到任何 {fn}(<字面 id>) 呼叫，表或函式名改了？"
    assert not asked - have, f"{rel}: {name} 沒有 {sorted(asked - have)}"
