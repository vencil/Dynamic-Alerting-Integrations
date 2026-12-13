"""`jsx-loader.html` 的 `TOOL_ALIASES` 只把舊 key 導向現存的工具（#4783）。

為什麼
------
portal 工具退役或併入另一支之後，舊 key 仍留在外部書籤與舊文件連結裡。
jsx-loader 對不認得的 key 會去載 `dist/<key>.js`，載不到就是一頁錯誤；
`TOOL_ALIASES` 把舊 key 導到取代它的工具（值可帶 `?tab=...`），`null` 表示
退役、沒有取代者，頁面明說。

這張表是唯一允許手寫的工具清單（其餘一律由 `tool-registry.yaml` 生成），
所以它沒有生成器替它對帳。本檔釘住三件事：

1. 每個非 null 的目標（去掉 `?` 之後）是 `CUSTOM_FLOW_MAP` 的 key——
   `CUSTOM_FLOW_MAP` 由 `sync_tool_registry.py` 從 registry 生成，所以等於
   「目標是現役工具」。
2. 沒有任何 alias 本身仍是現役 key（否則現役工具會被導走）。
3. 退役 key 不在 registry 裡（與 2 同義，但直接讀 registry，不經生成物）。

只讀檔，不跑 node。
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
LOADER = REPO / "docs" / "assets" / "jsx-loader.html"
REGISTRY = REPO / "docs" / "assets" / "tool-registry.yaml"

_ENTRY = re.compile(r"^\s*'([a-z0-9-]+)':\s*(null|'([^']*)')\s*,?\s*$")


def _object_block(text: str, var: str) -> dict[str, str | None]:
    m = re.search(r"var " + var + r" = \{\n(.*?)\n\s*\};", text, re.S)
    assert m, f"{var} not found in jsx-loader.html"
    out: dict[str, str | None] = {}
    for line in m.group(1).splitlines():
        if not line.strip():
            continue
        e = _ENTRY.match(line)
        assert e, f"{var}: unparsed line {line!r}"
        out[e.group(1)] = None if e.group(2) == "null" else e.group(3)
    return out


def _loader() -> str:
    return LOADER.read_text(encoding="utf-8")


def test_alias_table_is_not_empty():
    assert _object_block(_loader(), "TOOL_ALIASES")


def test_every_alias_target_is_a_live_tool_key():
    text = _loader()
    live = _object_block(text, "CUSTOM_FLOW_MAP")
    bad = {
        old: target
        for old, target in _object_block(text, "TOOL_ALIASES").items()
        if target is not None and target.split("?", 1)[0] not in live
    }
    assert bad == {}, f"alias targets that are no tool key: {bad}"


def test_no_alias_shadows_a_live_key():
    text = _loader()
    live = set(_object_block(text, "CUSTOM_FLOW_MAP"))
    registry = {t["key"] for t in yaml.safe_load(REGISTRY.read_text(encoding="utf-8"))["tools"]}
    aliases = set(_object_block(text, "TOOL_ALIASES"))
    assert aliases & live == set()
    assert aliases & registry == set()
